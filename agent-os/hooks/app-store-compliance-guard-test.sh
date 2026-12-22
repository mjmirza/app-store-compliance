#!/usr/bin/env bash
# Test gauntlet for app-store-compliance-guard.sh
# Covers positive, negative, override, fail-open, hook-mode silence, and stress cases.
# @register: no
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
GUARD="$HERE/app-store-compliance-guard.sh"
[ -x "$GUARD" ] || GUARD="bash $HERE/app-store-compliance-guard.sh"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); printf 'PASS  %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); printf 'FAIL  %s\n' "$1"; }
# A privacy manifest is a plist. The validator rejects anything it cannot parse, so fixtures carry a real one.
PLIST_EMPTY='<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict/></plist>'

mk_ios_bad() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/App"
  printf '<plist><dict></dict></plist>' > "$d/App/Info.plist"
  printf 'import CoreLocation\nclass A { func signIn(){} func createAccount(){} }\nlet m=CLLocationManager()\nlet u="https://staging.example.com"\nimport Stripe\n' > "$d/App/X.swift"
  echo "$d"
}
mk_ios_clean() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/App"
  printf '<plist><dict><key>NSCameraUsageDescription</key><string>Scan receipts to log expenses</string><key>NSLocationWhenInUseUsageDescription</key><string>Show nearby stores on the map</string><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$d/App/Info.plist"
  printf '%s' "$PLIST_EMPTY" > "$d/App/PrivacyInfo.xcprivacy"
  printf 'import StoreKit\nimport CoreLocation\nimport AVFoundation\nclass A { func signIn(){} func createAccount(){} func deleteAccount(){} func restorePurchases(){} }\nlet dev=AVCaptureDevice.default(for:.video)\nlet m=CLLocationManager()\nlet p="https://api.realbackend.io"\nlet policy="https://realbackend.io/privacy-policy"\nlet prod:SKProduct?=nil\n' > "$d/App/X.swift"
  echo "$d"
}
mk_android_bad() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/app/src/main"
  printf '<manifest><uses-permission android:name="android.permission.ACCESS_BACKGROUND_LOCATION"/></manifest>' > "$d/app/src/main/AndroidManifest.xml"
  printf 'android { defaultConfig { targetSdkVersion 30 } }\n' > "$d/app/build.gradle"
  echo "$d"
}

# The four known FALSE-POSITIVE scenarios, which must all stay SILENT: a localhost only inside
# #if DEBUG (never shipped), a location usage description in the modern INFOPLIST_KEY build-setting
# form, example.com used as test input inside a Tests dir (never shipped), and the bare word "Adjust".
mk_ios_precision_safe() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/App.xcodeproj" "$d/App" "$d/AppTests"
  printf 'INFOPLIST_KEY_NSLocationWhenInUseUsageDescription = "for prayer times";\nITSAppUsesNonExemptEncryption = NO;\n' > "$d/App.xcodeproj/project.pbxproj"
  printf '%s' "$PLIST_EMPTY" > "$d/App/PrivacyInfo.xcprivacy"
  printf 'import CoreLocation\nimport SwiftUI\nlet m = CLLocationManager()\nlet policy = "https://app.com/privacy-policy"\nvar base: String {\n#if DEBUG\nreturn "http://localhost:8787"\n#else\nreturn "https://prod.app.com"\n#endif\n}\nstruct V: View { var body: some View { TextField("Search", text: .constant("")) } }\nlet label = "Adjust times"\n' > "$d/App/Main.swift"
  printf 'let testURL = "https://example.com/x"\n' > "$d/AppTests/T.swift"
  echo "$d"
}

# The SAME four categories as REAL shipped violations, which must all FIRE (no blind spot): a
# release-reachable localhost string, CLLocationManager with no usage description, a real tracking
# SDK (AdjustConfig), and lorem ipsum in shipped (non-test) source.
mk_ios_precision_real() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/App.xcodeproj" "$d/App"
  printf 'X=1;\n' > "$d/App.xcodeproj/project.pbxproj"
  printf 'import CoreLocation\nimport AdjustSdk\nlet m = CLLocationManager()\nlet staging = "http://localhost:9000"\nlet cfg = AdjustConfig(appToken:"x")\nlet copy = "lorem ipsum dolor sit"\n' > "$d/App/Main.swift"
  echo "$d"
}

mk_ios_bad_nutrition() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/App"
  printf '<plist><dict></dict></plist>' > "$d/App/Info.plist"
  printf 'import Foundation\nlet email = "test@example.com"\n' > "$d/App/X.swift"
  echo "$d"
}

mk_android_bad_privacy() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/app/src/main"
  printf '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><uses-permission android:name="com.google.android.gms.permission.AD_ID"/><uses-permission android:name="android.permission.READ_STEPS"/><uses-permission android:name="android.permission.READ_CONTACTS"/></manifest>' > "$d/app/src/main/AndroidManifest.xml"
  printf 'android { defaultConfig { targetSdkVersion 34 } }\n' > "$d/app/build.gradle"
  printf 'class MyActivity { void test() { requestPermissions(new String[]{"camera"}, 1); HealthConnectClient client = null; contacts = "john"; } }\n' > "$d/app/src/main/MyActivity.java"
  echo "$d"
}

mk_web_bad() {
  local d; d="$(mktemp -d)"; mkdir -p "$d"
  printf '{"name": "test-web"}' > "$d/package.json"
  printf '<html><body><script>localStorage.setItem("token", "secret"); sessionStorage.setItem("session", "xyz"); indexedDB.open("db"); gtag("event", "test"); document.cookie = "user=john"; processData("sensitivedata");</script></body></html>' > "$d/index.html"
  echo "$d"
}

mk_web_clean() {
  local d; d="$(mktemp -d)"; mkdir -p "$d"
  printf '{"name": "test-web"}' > "$d/package.json"
  printf '<html><body><script>encryptedStorage("token"); clearSessionStorage(); encryptDatabase(); consentTracking(); cookieBanner(); GDPR();</script></body></html>' > "$d/index.html"
  echo "$d"
}

# Flutter with a required-reason plugin and no PrivacyInfo.xcprivacy anywhere.
mk_flutter_bad() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/Runner" "$d/lib"
  printf 'name: t\ndependencies:\n  permission_handler: ^11.0.0\n' > "$d/pubspec.yaml"
  printf "import 'package:permission_handler/permission_handler.dart';\nvoid main(){Permission.camera.request();}\n" > "$d/lib/main.dart"
  printf '<plist><dict></dict></plist>' > "$d/ios/Runner/Info.plist"
  echo "$d"
}

# React Native + an undisclosed OTA updater (CodePush).
mk_rn_bad() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/App"
  printf '{"dependencies":{"react-native":"0.74.0","react-native-code-push":"^8.0.0"}}' > "$d/package.json"
  printf 'import codePush from "react-native-code-push";\ncodePush.sync();\n' > "$d/App.tsx"
  printf '<plist><dict></dict></plist>' > "$d/ios/App/Info.plist"
  echo "$d"
}

# Ionic/Capacitor thin wrapper. WebView present, fewer than 2 native-feel plugins.
mk_ionic_thin_wrapper() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/App" "$d/src"
  printf '{"dependencies":{"@capacitor/core":"^6.0.0","@ionic/angular":"^8.0.0"}}' > "$d/package.json"
  printf 'export default {};' > "$d/capacitor.config.ts"
  printf "import { Capacitor } from '@capacitor/core';\nconst wv = new WKWebView();\n" > "$d/src/app.ts"
  printf '<plist><dict></dict></plist>' > "$d/ios/App/Info.plist"
  echo "$d"
}

# Same shape but with 3 distinct native-feel plugins. Thin-wrapper must NOT fire.
mk_ionic_native_shell() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/App" "$d/src"
  printf '{"dependencies":{"@capacitor/core":"^6.0.0","@ionic/angular":"^8.0.0"}}' > "$d/package.json"
  printf 'export default {};' > "$d/capacitor.config.ts"
  printf "import { Capacitor } from '@capacitor/core';\nimport '@capacitor/status-bar';\nimport '@capacitor/splash-screen';\nimport '@capacitor/push-notifications';\nconst wv = new WKWebView();\n" > "$d/src/app.ts"
  printf '<plist><dict></dict></plist>' > "$d/ios/App/Info.plist"
  echo "$d"
}

# Flutter, Android-only (no ios/ folder at all). The iOS-only privacy-manifest check must
# NOT fire, since flutter build appbundle/apk never touches Info.plist or PrivacyInfo.xcprivacy.
mk_flutter_android_only() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/android/app/src/main" "$d/lib"
  printf 'name: t\ndependencies:\n  permission_handler: ^11.0.0\n' > "$d/pubspec.yaml"
  printf "import 'package:permission_handler/permission_handler.dart';\nvoid main(){Permission.camera.request();}\n" > "$d/lib/main.dart"
  printf '<manifest xmlns:android="http://schemas.android.com/apk/res/android"></manifest>' > "$d/android/app/src/main/AndroidManifest.xml"
  echo "$d"
}

# Monorepo layout: root package.json is tooling-only, the real RN app lives at apps/mobile/.
mk_rn_monorepo() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/apps/mobile/ios/App"
  printf '{"name":"tooling-root","private":true}' > "$d/package.json"
  printf '{"dependencies":{"react-native":"0.74.0"}}' > "$d/apps/mobile/package.json"
  printf '<plist><dict></dict></plist>' > "$d/apps/mobile/ios/App/Info.plist"
  echo "$d"
}

# A config.xml that is NOT Cordova (no <widget>/xmlns:cdv marker). Must not flip IS_IONIC.
mk_unrelated_config_xml() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/App"
  printf '<configuration><appSettings></appSettings></configuration>' > "$d/config.xml"
  printf '<plist><dict></dict></plist>' > "$d/ios/App/Info.plist"
  echo "$d"
}

# A real-world scenario: a full cross-platform Flutter repo with BOTH ios/ and
# android/ folders committed (the normal case), building only for Android.
mk_flutter_both_platforms() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/Runner" "$d/android/app/src/main" "$d/lib"
  printf 'name: t\ndependencies:\n  permission_handler: ^11.0.0\n' > "$d/pubspec.yaml"
  printf "import 'package:permission_handler/permission_handler.dart';\nvoid main(){Permission.camera.request();}\n" > "$d/lib/main.dart"
  printf '<plist><dict></dict></plist>' > "$d/ios/Runner/Info.plist"
  printf '<manifest xmlns:android="http://schemas.android.com/apk/res/android"></manifest>' > "$d/android/app/src/main/AndroidManifest.xml"
  echo "$d"
}

# 1 positive. iOS with violations blocks
D="$(mk_ios_bad)"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q 'CRITICAL' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "iOS violations block (exit 2, has CRITICAL)" || bad "iOS violations block"
rm -rf "$D"

# 2 positive. Android background location blocks
D="$(mk_android_bad)"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q 'GOOGLE-PERM-BACKGROUND-LOCATION' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "Android bg location blocks" || bad "Android bg location blocks"
rm -rf "$D"

# 3 negative. Clean iOS passes
D="$(mk_ios_clean)"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
if [ "$RC" -eq 0 ]; then ok "Clean iOS passes (exit 0)"; else bad "Clean iOS passes (got $RC) :: $(grep CRITICAL <<<"$OUT")"; fi
rm -rf "$D"

# 4 override. APP_STORE_GUARD_OK=1 allows despite critical
D="$(mk_ios_bad)"; OUT="$(APP_STORE_GUARD_OK=1 bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && ok "Override allows critical (exit 0)" || bad "Override allows critical (got $RC)"
rm -rf "$D"

# 5 hook mode. Non-submission command stays silent
OUT="$(printf '{"tool_input":{"command":"ls -la"}}' | bash "$GUARD" 2>&1)"; RC=$?
[ -z "$OUT" ] && [ "$RC" -eq 0 ] && ok "Hook mode silent on non-submission command" || bad "Hook mode silent (rc=$RC out=$OUT)"

# 6 hook mode. Submission command runs the scan
D="$(mk_ios_bad)"; OUT="$(printf '{"tool_input":{"command":"fastlane deliver --submit"}}' | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "Hook mode runs scan on submission command" || bad "Hook mode runs scan (rc=$RC)"
rm -rf "$D"

# 7 a non-existent dir does not crash and never reads as a clean pass
OUT="$(bash "$GUARD" /no/such/dir/here 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && ok "Missing dir is reported (exit 1)" || bad "Missing dir is reported (got $RC)"

# 8 stress. Malformed JSON stdin does not crash
OUT="$(printf '%s' '{not valid json [[[ command : oops }}}' | bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && ok "Malformed JSON stdin fail-open" || bad "Malformed JSON stdin (got $RC)"

# 9 stress. Empty stdin must not hang, and the named empty directory is not a project.
D="$(mktemp -d)"
OUT="$(printf '' | bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q '^NOT CHECKED\.' <<<"$OUT" && ok "Empty stdin handled" || bad "Empty stdin handled (got $RC)"
rm -rf "$D"

# 9b fail-open. Hook mode with an empty payload must not fall back to scanning the working directory
D="$(mk_ios_bad)"; OUT="$(cd "$D" && printf '' | bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && [ -z "$OUT" ] && ok "Empty hook payload exits 0 without scanning cwd" || bad "Empty hook payload scanned cwd (rc=$RC)"
rm -rf "$D"

# 10 precision. The four known false-positive scenarios must NOT fire (no false alarms).
D="$(mk_ios_precision_safe)"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
if grep -Eq 'STAGING-BACKEND|MISSING-USAGE-DESCRIPTION|BOTH-PLACEHOLDER|MISSING-ATT' <<<"$OUT" || [ "$RC" -ne 0 ]; then
  bad "Precision: false positives silent (rc=$RC, leaked: $(grep -Eo 'STAGING-BACKEND|MISSING-USAGE-DESCRIPTION|BOTH-PLACEHOLDER|MISSING-ATT' <<<"$OUT" | paste -sd, -))"
else ok "Precision: #if-DEBUG localhost, INFOPLIST_KEY location, example.com-in-Tests, word Adjust all stay silent"; fi
rm -rf "$D"

# 11 no blind spot. The SAME four categories as real shipped violations must STILL fire.
D="$(mk_ios_precision_real)"; OUT="$(bash "$GUARD" "$D" 2>&1)"
MISS=""
for pat in STAGING-BACKEND MISSING-USAGE-DESCRIPTION BOTH-PLACEHOLDER MISSING-ATT; do
  grep -q "$pat" <<<"$OUT" || MISS="$MISS $pat"
done
[ -z "$MISS" ] && ok "No blind spot: release localhost, no-usage location, AdjustConfig, lorem ipsum all still fire" || bad "No blind spot: missed$MISS"
rm -rf "$D"

# 12 Apple Privacy Nutrition Labels violation blocks
D="$(mk_ios_bad_nutrition)"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q 'APPLE-PRIVACY-NUTRITION-LABELS' <<<"$OUT" && ok "Apple missing nutrition labels blocks" || bad "Apple missing nutrition labels blocks"
rm -rf "$D"

# 13 Android user disclosures, AD_ID, runtime permission checks, health permissions block
D="$(mk_android_bad_privacy)"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
MISS_AND=""
for pat in ANDROID-USER-DATA-DISCLOSURE ANDROID-ADVERTISING-ID ANDROID-RUNTIME-PERMISSIONS ANDROID-HEALTH-PERMISSIONS; do
  grep -q "$pat" <<<"$OUT" || MISS_AND="$MISS_AND $pat"
done
[ -z "$MISS_AND" ] && ok "Android bad privacy checks all fire" || bad "Android bad privacy checks missed:$MISS_AND"
rm -rf "$D"

# 14 Web bad privacy checks (GDPR, cookie, localStorage, sessionStorage, IndexedDB, tracking)
D="$(mk_web_bad)"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
MISS_WEB=""
for pat in WEB-GDPR-COMPLIANCE WEB-COOKIE-CONSENT WEB-LOCAL-STORAGE WEB-SESSION-STORAGE WEB-INDEXEDDB WEB-TRACKING-TECHNOLOGIES; do
  grep -q "$pat" <<<"$OUT" || MISS_WEB="$MISS_WEB $pat"
done
[ -z "$MISS_WEB" ] && [ "$RC" -eq 2 ] && ok "Web bad privacy checks all fire (exit 2)" || bad "Web bad privacy checks missed:$MISS_WEB or wrong exit code ($RC)"
rm -rf "$D"

# 15 Web clean privacy checks pass
D="$(mk_web_clean)"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
if [ "$RC" -eq 0 ] && ! grep -q 'WEB-' <<<"$OUT"; then
  ok "Web clean privacy passes (exit 0)"
else
  bad "Web clean privacy passes (got $RC) :: $(grep -E 'WEB-' <<<"$OUT")"
fi
rm -rf "$D"

# 16 Subscription hard-cancel block (phone/mail/in-person only)
D="$(mktemp -d)"; mkdir -p "$D"
printf '{"name":"t"}' > "$D/package.json"
printf '<html><body>Your subscription auto-renews monthly. Call us to cancel at 1-800-555-0100.</body></html>' > "$D/index.html"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q 'BOTH-SUBSCRIPTION-HARD-CANCEL' <<<"$OUT" && ok "Subscription phone-only cancel blocks" || bad "Subscription phone-only cancel blocks"
rm -rf "$D"

# 17 Subscription self-service cancel stays silent
D="$(mktemp -d)"; mkdir -p "$D"
printf '{"name":"t"}' > "$D/package.json"
printf '<html><body>Your membership auto-renews monthly. Cancel any time from Account Settings.</body></html>' > "$D/index.html"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
if ! grep -q 'BOTH-SUBSCRIPTION-HARD-CANCEL' <<<"$OUT"; then
  ok "Subscription self-service cancel stays silent"
else
  bad "Subscription self-service cancel stays silent"
fi
rm -rf "$D"

# 18 Flutter framework detected + privacy manifest gap blocks
D="$(mk_flutter_bad)"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
if grep -q 'Flutter=1' <<<"$OUT" && grep -q 'FLUTTER-PRIVACY-MANIFEST-MISSING' <<<"$OUT" && [ "$RC" -eq 2 ]; then
  ok "Flutter detected, missing privacy manifest blocks"
else
  bad "Flutter detected, missing privacy manifest blocks (rc=$RC)"
fi
rm -rf "$D"

# 19 React Native + undisclosed CodePush OTA fires (non-critical, does not block alone)
D="$(mk_rn_bad)"; OUT="$(bash "$GUARD" "$D" 2>&1)"
if grep -q 'ReactNative/Expo=1' <<<"$OUT" && grep -q 'RN-OTA-UNDECLARED' <<<"$OUT"; then
  ok "React Native detected, undisclosed CodePush OTA fires"
else
  bad "React Native detected, undisclosed CodePush OTA fires"
fi
rm -rf "$D"

# 20 Ionic thin wrapper (WebView, <2 native plugins) fires as HIGH (advisory heuristic, not a
# hard blocker per council review, since plugin-count is a proxy, not the real Apple 4.2 test)
D="$(mk_ionic_thin_wrapper)"; OUT="$(bash "$GUARD" "$D" 2>&1)"
if grep -q 'Ionic/Capacitor/Cordova=1' <<<"$OUT" && grep -q 'IONIC-4.2-THIN-WRAPPER' <<<"$OUT"; then
  ok "Ionic thin wrapper fires as high-severity advisory on 4.2 minimum functionality"
else
  bad "Ionic thin wrapper fires as high-severity advisory on 4.2 minimum functionality"
fi
rm -rf "$D"

# 21 Ionic with 3 distinct native-feel plugins does NOT trip the thin-wrapper false positive
D="$(mk_ionic_native_shell)"; OUT="$(bash "$GUARD" "$D" 2>&1)"
if ! grep -q 'IONIC-4.2-THIN-WRAPPER' <<<"$OUT"; then
  ok "Ionic with real native plugin shell stays silent on thin-wrapper"
else
  bad "Ionic with real native plugin shell stays silent on thin-wrapper (false positive)"
fi
rm -rf "$D"

# 22 Submission-command regex now catches Flutter, Capacitor, Ionic, EAS, Cordova build commands
MISS_CMD=""
for cmd in "flutter build ipa --release" "npx cap sync ios" "ionic capacitor build ios --prod" "eas build --platform ios" "cordova build ios --release"; do
  OUT="$(printf '{"tool_input":{"command":"%s"}}' "$cmd" | bash "$GUARD" 2>&1)"
  grep -q 'App Store Compliance Guard' <<<"$OUT" || MISS_CMD="$MISS_CMD [$cmd]"
done
[ -z "$MISS_CMD" ] && ok "Submission regex catches flutter/cap/ionic/eas/cordova build commands" || bad "Submission regex missed:$MISS_CMD"

# 23 Council-found bug fix: Flutter Android-only build must NOT trigger the iOS-only privacy check
D="$(mk_flutter_android_only)"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
if ! grep -q 'FLUTTER-PRIVACY-MANIFEST-MISSING' <<<"$OUT"; then
  ok "Flutter Android-only build stays silent on iOS-only privacy check"
else
  bad "Flutter Android-only build wrongly fired the iOS-only privacy check (rc=$RC)"
fi
rm -rf "$D"

# 24 Council-found bug fix: monorepo detection scans every package.json, not just the first
D="$(mk_rn_monorepo)"; OUT="$(bash "$GUARD" "$D" 2>&1)"
if grep -q 'ReactNative/Expo=1' <<<"$OUT"; then
  ok "Monorepo React Native detected via nested apps/mobile/package.json"
else
  bad "Monorepo React Native detected via nested apps/mobile/package.json"
fi
rm -rf "$D"

# 25 Council-found bug fix: an unrelated config.xml (no Cordova widget marker) must not flip IS_IONIC
D="$(mk_unrelated_config_xml)"; OUT="$(bash "$GUARD" "$D" 2>&1)"
if grep -q 'Ionic/Capacitor/Cordova=0' <<<"$OUT"; then
  ok "Unrelated config.xml (no widget marker) stays silent on Ionic detection"
else
  bad "Unrelated config.xml (no widget marker) stays silent on Ionic detection"
fi
rm -rf "$D"

# 26 Command overrides file-tree presence for a both-platforms repo (docs/CROSS-PLATFORM-FRAMEWORKS.md)
D="$(mk_flutter_both_platforms)"
OUT_APK="$(printf '{"tool_input":{"command":"flutter build apk --release"}}' | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"
OUT_IPA="$(printf '{"tool_input":{"command":"flutter build ipa --release"}}' | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"
if ! grep -q 'FLUTTER-PRIVACY-MANIFEST-MISSING' <<<"$OUT_APK" && grep -q 'FLUTTER-PRIVACY-MANIFEST-MISSING' <<<"$OUT_IPA"; then
  ok "Command-aware gate: apk build silent, ipa build fires, on the SAME both-platforms repo"
else
  bad "Command-aware gate: apk build silent, ipa build fires, on the SAME both-platforms repo"
fi
rm -rf "$D"

# 27 Donation link to a funding platform fires the Payments-policy finding on an Android tree
D="$(mktemp -d)"; mkdir -p "$D/app/src/main/java/t"
printf '<manifest package="t"/>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 36 } }\n' > "$D/app/build.gradle"
printf 'val donate = "https://opencollective.com/example/donate"\n' > "$D/app/src/main/java/t/Src.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-PAYMENTS-DONATION-LINK' <<<"$OUT" && ok "Open Collective donate link fires the Payments finding" || bad "Open Collective donate link fires the Payments finding"
rm -rf "$D"

# 28 Play billing with no refund-review handling surfaces the chargeback-liability finding
D="$(mktemp -d)"; mkdir -p "$D/app/src/main/java/t"
printf '<manifest package="t"/>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 36 } }\n' > "$D/app/build.gradle"
printf 'import com.android.billingclient.api.BillingClient\nval c = BillingClient.newBuilder(ctx)\n' > "$D/app/src/main/java/t/Src.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-PLAY-CHARGEBACK-LIABILITY' <<<"$OUT" && ok "Play billing without ReviewRefund handling surfaces chargeback liability" || bad "Play billing without ReviewRefund handling surfaces chargeback liability"
rm -rf "$D"

# 29 Play billing WITH refund-review handling stays silent on the chargeback finding
D="$(mktemp -d)"; mkdir -p "$D/app/src/main/java/t"
printf '<manifest package="t"/>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 36 } }\n' > "$D/app/build.gradle"
printf 'import com.android.billingclient.api.BillingClient\nfun onRtdn(n: PendingRefundReviewNotification) { reviewRefund(n) }\n' > "$D/app/src/main/java/t/Src.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +GOOGLE-PLAY-CHARGEBACK-LIABILITY ' <<<"$OUT" && bad "Play billing with ReviewRefund handling stays silent" || ok "Play billing with ReviewRefund handling stays silent"
rm -rf "$D"

# 30 SIWA relay allowlist with only the old domain fires
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
printf 'let ok = email.hasSuffix("privaterelay.appleid.com")\n' > "$D/App/A.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-4.0-SIWA-RELAY-DOMAIN' <<<"$OUT" && ok "SIWA relay allowlist missing private.icloud.com fires" || bad "SIWA relay allowlist missing private.icloud.com fires"
rm -rf "$D"

# 31 SIWA relay allowlist with both domains stays silent
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
printf 'let ok = email.hasSuffix("privaterelay.appleid.com") || email.hasSuffix("private.icloud.com")\n' > "$D/App/A.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +APPLE-4\.0-SIWA-RELAY-DOMAIN ' <<<"$OUT" && bad "SIWA relay allowlist with both domains stays silent" || ok "SIWA relay allowlist with both domains stays silent"
rm -rf "$D"

# 32 External purchase link with no storefront gating fires
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
printf 'ExternalPurchaseLink.open()\n' > "$D/App/A.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-3.1.1-EXTERNAL-LINK-REGION-GATING' <<<"$OUT" && ok "External purchase link without storefront gating fires" || bad "External purchase link without storefront gating fires"
rm -rf "$D"

# 33 External purchase link gated on the storefront stays silent
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
printf 'if Storefront.current?.countryCode == "USA" { ExternalPurchaseLink.open() }\n' > "$D/App/A.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +APPLE-3\.1\.1-EXTERNAL-LINK-REGION-GATING ' <<<"$OUT" && bad "External purchase link gated on storefront stays silent" || ok "External purchase link gated on storefront stays silent"
rm -rf "$D"

# 34 Declared Age Range without RESCIND_CONSENT fires
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
printf 'let r = DeclaredAgeRange.request()\n' > "$D/App/A.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-5.1.1-RESCIND-CONSENT-UNHANDLED' <<<"$OUT" && ok "Declared Age Range without RESCIND_CONSENT fires" || bad "Declared Age Range without RESCIND_CONSENT fires"
rm -rf "$D"

# 35 On-Demand Resources usage fires the deprecation finding
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
printf 'let req = NSBundleResourceRequest(tags: ["level2"])\n' > "$D/App/A.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-ODR-DEPRECATED-27' <<<"$OUT" && ok "On-Demand Resources usage fires" || bad "On-Demand Resources usage fires"
rm -rf "$D"

# 36 READ_CONTACTS on an API 37 target fires the contact-picker finding
D="$(mktemp -d)"; mkdir -p "$D/app/src/main/java/t"
printf '<manifest package="t"/>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 37 } buildTypes { release { minifyEnabled true } } }\n' > "$D/app/build.gradle"
printf 'val p = "android.permission.READ_CONTACTS"\n' > "$D/app/src/main/java/t/Src.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-CONTACTS-PICKER-REQUIRED' <<<"$OUT" && ok "READ_CONTACTS at API 37 fires contact-picker finding" || bad "READ_CONTACTS at API 37 fires contact-picker finding"
rm -rf "$D"

# 37 READ_CONTACTS on an API 36 target stays silent on the API 37 finding
D="$(mktemp -d)"; mkdir -p "$D/app/src/main/java/t"
printf '<manifest package="t"/>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 36 } buildTypes { release { minifyEnabled true } } }\n' > "$D/app/build.gradle"
printf 'val p = "android.permission.READ_CONTACTS"\n' > "$D/app/src/main/java/t/Src.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +GOOGLE-CONTACTS-PICKER-REQUIRED ' <<<"$OUT" && bad "READ_CONTACTS at API 36 stays silent on the API 37 finding" || ok "READ_CONTACTS at API 36 stays silent on the API 37 finding"
rm -rf "$D"

# 38 Local network discovery on API 37 without ACCESS_LOCAL_NETWORK fires
D="$(mktemp -d)"; mkdir -p "$D/app/src/main/java/t"
printf '<manifest package="t"/>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 37 } buildTypes { release { minifyEnabled true } } }\n' > "$D/app/build.gradle"
printf 'val nsd = getSystemService(NsdManager::class.java)\n' > "$D/app/src/main/java/t/Src.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'ANDROID-LOCAL-NETWORK-PERMISSION' <<<"$OUT" && ok "NsdManager at API 37 without ACCESS_LOCAL_NETWORK fires" || bad "NsdManager at API 37 without ACCESS_LOCAL_NETWORK fires"
rm -rf "$D"

# 39 Foreground service used for geofencing fires
D="$(mktemp -d)"; mkdir -p "$D/app/src/main/java/t"
printf '<manifest package="t"/>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 36 } buildTypes { release { minifyEnabled true } } }\n' > "$D/app/build.gradle"
printf 'val perm = "android.permission.FOREGROUND_SERVICE_LOCATION"; fun geofenceLoop() {}\n' > "$D/app/src/main/java/t/Src.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-FGS-GEOFENCE-REMOVED' <<<"$OUT" && ok "FGS geofencing fires" || bad "FGS geofencing fires"
rm -rf "$D"

# 40 Random chat app without minor blocking fires critical
D="$(mktemp -d)"; mkdir -p "$D/app/src/main/java/t"
printf '<manifest package="t"/>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 36 } buildTypes { release { minifyEnabled true } } }\n' > "$D/app/build.gradle"
printf 'val tagline = "random chat with strangers"\n' > "$D/app/src/main/java/t/Src.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-ANON-CHAT-MINOR-BLOCK' <<<"$OUT" && ok "Random chat without minor blocking fires" || bad "Random chat without minor blocking fires"
rm -rf "$D"

# 41 Release build without minifyEnabled true fires the R8 finding
D="$(mktemp -d)"; mkdir -p "$D/app/src/main/java/t"
printf '<manifest package="t"/>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 36 } buildTypes { release { minifyEnabled true } } }\n' > "$D/app/build.gradle"
printf 'val x = 1\n' > "$D/app/src/main/java/t/Src.kt"
printf 'android { defaultConfig { targetSdkVersion 36 } buildTypes { release { minifyEnabled false } } }\n' > "$D/app/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'ANDROID-R8-OPTIMIZATION-MISSING' <<<"$OUT" && ok "Missing R8 minify fires" || bad "Missing R8 minify fires"
rm -rf "$D"

# 42 Pipeline script calling the removed ASC age-rating endpoint fires critical
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
printf '// curl https://api.appstoreconnect.apple.com/v1/appStoreVersions/123/ageRatingDeclaration\n' > "$D/App/A.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-ASCAPI-AGERATING-ENDPOINT-REMOVED' <<<"$OUT" && ok "Removed ASC age-rating endpoint in a script fires" || bad "Removed ASC age-rating endpoint in a script fires"
rm -rf "$D"

# 43 A vendored build.gradle.kts under node_modules must not switch the Android section on for an iOS-only app
D="$(mktemp -d)"; mkdir -p "$D/node_modules/react-native" "$D/ios"
printf '{"name":"x"}' > "$D/package.json"
touch "$D/node_modules/react-native/build.gradle.kts" "$D/ios/Podfile"
OUT="$(bash "$GUARD" "$D" 2>&1)"
if grep -q 'Android=0' <<<"$OUT" && ! grep -Eq '^\s+\[(CRITICAL|HIGH|MEDIUM)\]\s+(ANDROID|GOOGLE)-' <<<"$OUT"; then ok "Vendored gradle file does not flip Android on"; else bad "Vendored gradle file does not flip Android on"; fi
rm -rf "$D"

# 44 NSPrivacyTracking true with no NSPrivacyTrackingDomains is the ITMS-91064 upload rejection and must block
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/App/Info.plist"
printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>NSPrivacyTracking</key><true/><key>NSPrivacyTrackingDomains</key><array/></dict></plist>' > "$D/App/PrivacyInfo.xcprivacy"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q 'APPLE-ITMS-91064-TRACKING-NO-DOMAINS' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "Tracking true with empty domains blocks" || bad "Tracking true with empty domains blocks (rc=$RC)"
rm -rf "$D"

# 45 A manifest that is not a plist cannot be compiled by Xcode, so it is a finding, never a silent pass
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/App/Info.plist"
printf '{}' > "$D/App/PrivacyInfo.xcprivacy"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-MANIFEST-UNREADABLE' <<<"$OUT" && ok "Malformed manifest fires" || bad "Malformed manifest fires"
rm -rf "$D"

# 46 A manifest inside a Tests dir is a fixture, not a shipped manifest, and is not validated
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/AppTests/Fixtures"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/App/Info.plist"
printf '%s' "$PLIST_EMPTY" > "$D/App/PrivacyInfo.xcprivacy"
printf '{}' > "$D/AppTests/Fixtures/PrivacyInfo.xcprivacy"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-MANIFEST-UNREADABLE' <<<"$OUT" && bad "Manifest fixture under Tests is skipped" || ok "Manifest fixture under Tests is skipped"

# 47 A Python virtualenv inside the project is not app source. Its vendored JSON mentions betting,
# background location, and localhost, none of which the app ships.
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/app/src/main" "$D/tool/.venv/lib/python3.12/site-packages/api"
printf '<plist/>' > "$D/App/Info.plist"
printf '<manifest package="t"/>' > "$D/app/src/main/AndroidManifest.xml"
printf '{"a": "fixed-odds betting", "b": "ACCESS_BACKGROUND_LOCATION", "c": "http://localhost:8080"}\n' > "$D/tool/.venv/lib/python3.12/site-packages/api/discovery.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +(APPLE-GAMBLING-BRAZIL-LICENSE|APPLE-2\.1-STAGING-BACKEND|GOOGLE-PERM-BACKGROUND-LOCATION) ' <<<"$OUT" && bad "Virtualenv contents are not scanned as app source" || ok "Virtualenv contents are not scanned as app source"
rm -rf "$D"

# 48 Many privacy manifests, as every CocoaPods or SPM project has. `find | grep -q .` exited 141
# under pipefail once grep stopped reading, and reported the app's own manifest missing.
D="$(mktemp -d)"; mkdir -p "$D/ios/Runner" "$D/lib"
printf 'name: t\ndependencies:\n  permission_handler: ^11.0.0\n' > "$D/pubspec.yaml"
printf "import 'package:permission_handler/permission_handler.dart';\n" > "$D/lib/main.dart"
printf '<plist><dict></dict></plist>' > "$D/ios/Runner/Info.plist"
printf '{}' > "$D/ios/Runner/PrivacyInfo.xcprivacy"
for i in $(seq 1 1500); do mkdir -p "$D/ios/Pods/SomeVendoredPod$i/Resources"; printf '{}' > "$D/ios/Pods/SomeVendoredPod$i/Resources/PrivacyInfo.xcprivacy"; done
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +(FLUTTER|APPLE)-PRIVACY-MANIFEST-MISSING ' <<<"$OUT" && bad "Existing privacy manifest is found among many (no SIGPIPE under pipefail)" || ok "Existing privacy manifest is found among many (no SIGPIPE under pipefail)"
rm -rf "$D"

# 49 A project that itself sits under folders named build and test is still scanned. Exclusions
# apply only below the project root.
P="$(mktemp -d)"; D="$P/build/test/app"; mkdir -p "$D"
S="$(mk_ios_bad)"; cp -R "$S/." "$D/"; rm -rf "$S"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q 'APPLE-3.1.1-EXTERNAL-PAYMENT' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "Project under build/ and test/ parent folders is still scanned" || bad "Project under build/ and test/ parent folders is still scanned (rc=$RC)"
rm -rf "$P"

# 50 NSPrivacyCollectedDataTypes lives in PrivacyInfo.xcprivacy, so declaring it there satisfies the check.
D="$(mk_ios_bad_nutrition)"
printf '<plist><dict><key>NSPrivacyCollectedDataTypes</key><array/></dict></plist>' > "$D/App/PrivacyInfo.xcprivacy"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +APPLE-PRIVACY-NUTRITION-LABELS ' <<<"$OUT" && bad "Privacy manifest declaring collected data types satisfies nutrition labels" || ok "Privacy manifest declaring collected data types satisfies nutrition labels"
rm -rf "$D"

# 51 Lowercase test folders (Flutter test/ and integration_test/, JS tests/) never ship either.
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/test"
printf '<plist/>' > "$D/App/Info.plist"
printf 'func deleteAccount() { api.delete("/users/me") }\n' > "$D/App/A.swift"
printf '// the outgoing page must finish sliding after it is deactivated\n' > "$D/test/T.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +APPLE-ACCOUNT-DELETION-WEAK ' <<<"$OUT" && bad "Words in a lowercase test/ folder are not app source" || ok "Words in a lowercase test/ folder are not app source"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
printf 'func deleteAccount() { accountService.remove() }\n' > "$D/App/Settings.swift"
printf 'func remove() { api.post("/users/me/deactivate") }\n' > "$D/App/AccountService.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +APPLE-ACCOUNT-DELETION-WEAK ' <<<"$OUT" && ok "acct-split an account deactivation endpoint in another file still counts" || bad "acct-split an account deactivation endpoint in another file still counts"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
printf 'func deleteAccount() { UIApplication.shared.open(Links.accountRemoval) }\n' > "$D/App/Settings.swift"
printf 'enum Links { static let accountRemoval = URL(string: "mailto:help@acme.example.io?subject=Delete")! }\n' > "$D/App/Links.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +APPLE-ACCOUNT-DELETION-WEAK ' <<<"$OUT" && ok "acct-mailto a deletion mailto kept in another file still counts" || bad "acct-mailto a deletion mailto kept in another file still counts"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
printf 'func deleteAccount() { api.delete("/me") }\n' > "$D/App/Settings.swift"
printf 'func disconnectDevice() { api.post("/devices/deactivate") }\n' > "$D/App/Device.swift"
printf 'let deleteButton = Button("Delete") { deleteAccount() }\n' > "$D/App/DeleteButton.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +APPLE-ACCOUNT-DELETION-WEAK ' <<<"$OUT" && bad "acct-device a device deactivation endpoint is not account removal" || ok "acct-device a device deactivation endpoint is not account removal"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
printf 'func deleteAccount() { accountService.remove() }\n' > "$D/App/Settings.swift"
printf 'func remove() { api.post("/accounts/deactivate") }\n' > "$D/App/AccountService.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +APPLE-ACCOUNT-DELETION-WEAK ' <<<"$OUT" && ok "acct-accounts an /accounts/deactivate endpoint in another file still counts" || bad "acct-accounts an /accounts/deactivate endpoint in another file still counts"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
printf 'func deleteAccount() { UIApplication.shared.open(Links.accountRemoval) }\n' > "$D/App/Settings.swift"
printf 'enum Links { static let accountRemoval = URL(string: "mailto:help@acme.example.io")! }\n' > "$D/App/Links.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +APPLE-ACCOUNT-DELETION-WEAK ' <<<"$OUT" && ok "acct-const a mailto on an account removal line still counts" || bad "acct-const a mailto on an account removal line still counts"
rm -rf "$D"
# A support mailto: link or a deactivate call in another file is not the way the account is removed.
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
printf 'func deleteAccount() { api.delete("/users/me") }\n' > "$D/App/A.swift"
printf 'let support = URL(string: "mailto:help@acme.example.io")\n' > "$D/App/Support.swift"
printf 'let deleteButton = Button("Delete") { deleteAccount() }\n' > "$D/App/DeleteButton.swift"
printf 'func pageDidHide() { player.deactivate() }\n' > "$D/App/Pager.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +APPLE-ACCOUNT-DELETION-WEAK ' <<<"$OUT" && bad "dw-1 a mailto: or deactivate in another file is not the deletion path" || ok "dw-1 a mailto: or deactivate in another file is not the deletion path"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
printf 'let support = URL(string: "mailto:help@acme.example.io")\n' > "$D/App/Support.swift"
printf 'func deleteAccount() {\n  open(URL(string: "mailto:help@acme.example.io?subject=Delete")!)\n}\n' > "$D/App/Settings.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'file\. App/Settings\.swift:2' <<<"$(grep -A1 'APPLE-ACCOUNT-DELETION-WEAK' <<<"$OUT")" && ok "dw-2 a deletion that only opens a mailto: link is flagged at that link" || bad "dw-2 a deletion that only opens a mailto: link is flagged at that link"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
printf 'func deleteAccount() { api.post("/users/me/deactivate") }\n' > "$D/App/Account.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +APPLE-ACCOUNT-DELETION-WEAK ' <<<"$OUT" && ok "dw-3 a deletion that only deactivates is flagged" || bad "dw-3 a deletion that only deactivates is flagged"
rm -rf "$D"
# The deletion is followed into the functions and constants it calls in other files.
dw_case() {  # name expect(fire|quiet) file content [file content ...]
  local name="$1" want="$2" D; shift 2; D="$(mktemp -d)"; mkdir -p "$D/App"
  printf '<plist/>' > "$D/App/Info.plist"
  while [ "$#" -ge 2 ]; do mkdir -p "$(dirname "$D/$1")"; printf '%b' "$2" > "$D/$1"; shift 2; done
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  if grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +APPLE-ACCOUNT-DELETION-WEAK ' <<<"$OUT"; then got=fire; else got=quiet; fi
  [ "$got" = "$want" ] && ok "$name" || bad "$name"
  rm -rf "$D"
}
# #2495. A deletion under the newer names is weak only when its own file holds the mailto or deactivate.
dw_case "dn-1 a real deleteUser beside a support mailto stays quiet" quiet \
  App/Login.swift 'func signIn() { auth.start() }\n' \
  App/A.swift 'func deleteUser() { api.delete("/users/me") }\n' \
  App/Support.swift 'let support = URL(string: "mailto:help@acme.example.io")\n'
dw_case "dn-2 a real delete_account beside a support mailto stays quiet" quiet \
  App/Login.swift 'func signIn() { auth.start() }\n' \
  App/A.swift 'func delete_account() { api.delete("/users/me") }\n' \
  App/Support.swift 'let support = URL(string: "mailto:help@acme.example.io")\n'
dw_case "dn-3 a real deleteMyAccount beside a support mailto stays quiet" quiet \
  App/Login.swift 'func signIn() { auth.start() }\n' \
  App/A.swift 'func deleteMyAccount() { api.delete("/users/me") }\n' \
  App/Support.swift 'let support = URL(string: "mailto:help@acme.example.io")\n'
dw_case "dn-4 a real requestAccountDeletion beside a support mailto stays quiet" quiet \
  App/Login.swift 'func signIn() { auth.start() }\n' \
  App/A.swift 'func requestAccountDeletion() { api.delete("/users/me") }\n' \
  App/Support.swift 'let support = URL(string: "mailto:help@acme.example.io")\n'
dw_case "dn-5 a DeleteAccountView with a real delete beside a support mailto stays quiet" quiet \
  App/Login.swift 'func signIn() { auth.start() }\n' \
  App/View.swift 'struct DeleteAccountView: View { var body: some View { Button("Delete") { api.delete("/users/me") } } }\n' \
  App/Support.swift 'let support = URL(string: "mailto:help@acme.example.io")\n'
dw_case "dn-6 a deactivated in a comment elsewhere stays quiet" quiet \
  App/Login.swift 'func signIn() { auth.start() }\n' \
  App/A.swift 'func deleteMyAccount() { api.delete("/users/me") }\n' \
  App/B.swift '// deactivated when the list is empty\nlet b = 1\n'
dw_case "dn-7 a support note in a comment of the deletion file stays quiet" quiet \
  App/Login.swift 'func signIn() { auth.start() }\n' \
  App/A.swift '// was mailto: before 2.0\nfunc deleteMyAccount() { api.delete("/users/me") }\n'
dw_case "dn-8 a DeleteAccountView that only opens a mailto is flagged" fire \
  App/Login.swift 'func signIn() { auth.start() }\n' \
  App/View.swift 'struct DeleteAccountView: View {\n  var body: some View { Link("Email us", destination: URL(string: "mailto:help@acme.example.io")!) }\n}\n'
dw_case "dn-9 a requestAccountDeletion that deactivates is flagged" fire \
  App/Login.swift 'func signIn() { auth.start() }\n' \
  App/A.swift 'func requestAccountDeletion() { api.post("/me/deactivate") }\n'
dw_case "dn-10 an app with no login gets no new finding" quiet \
  App/View.swift 'struct DeleteAccountView: View {\n  var body: some View { Link("Email us", destination: URL(string: "mailto:help@acme.example.io")!) }\n}\n'
dw_case "dn-11 a deleteUser app with a DeleteAccountView that links to support is judged as before" quiet \
  App/Login.swift 'func signIn() { auth.start() }\n' \
  App/A.swift 'func deleteUser() { api.delete("/users/me") }\n' \
  App/View.swift 'struct DeleteAccountView: View {\n  var body: some View { Link("Help", destination: URL(string: "mailto:help@acme.example.io")!) }\n}\n'
dw_case "dn-12 a deleteUser named only in a comment does not hide a mailto flow" fire \
  App/Login.swift 'func signIn() { auth.start() }\n' \
  App/View.swift '// deleteUser comes later\nstruct DeleteAccountView: View {\n  var body: some View { Link("Email us", destination: URL(string: "mailto:help@acme.example.io")!) }\n}\n'
dw_case "dn-13 a newer name only in a comment gets no finding" quiet \
  App/Login.swift 'func signIn() { auth.start() }\n' \
  App/A.swift '// AccountDeletion is planned\nlet mail = URL(string: "mailto:help@acme.example.io")\n'
dw_case "df-1 a deactivate in a service the deletion calls is flagged" fire \
  App/Settings.swift 'func deleteAccount() { accountService.remove() }\n' \
  App/AccountService.swift 'func remove() { currentUser.deactivate() }\n'
dw_case "df-2 a support mailto constant the deletion opens is flagged" fire \
  App/Settings.swift 'func deleteAccount() { UIApplication.shared.open(Links.supportEmail) }\n' \
  App/Links.swift 'enum Links {\n  static let supportEmail = URL(string: "mailto:help@acme.example.io")!\n}\n'
dw_case "df-3 a deactivate two calls away is flagged" fire \
  App/Settings.swift 'func deleteAccount() { accountService.remove() }\n' \
  App/AccountService.swift 'func remove() { session.end() }\n' \
  App/Session.swift 'class Session {\n  func end() {\n    currentUser.deactivate()\n  }\n}\n'
dw_case "df-4 a deletion through a closure that cannot be followed still reports" fire \
  App/V.swift 'struct V {\n  var onDelete: (() -> Void)?\n  func deleteAccount() { onDelete?() }\n}\n' \
  App/Support.swift 'let support = URL(string: "mailto:help@acme.example.io")\n'
dw_case "df-5 a deletion switch arm that opens a mailto constant is flagged" fire \
  App/Router.swift 'enum Route { case deleteAccount, faq }\nfunc go(_ r: Route) {\n  switch r {\n  case .deleteAccount:\n    UIApplication.shared.open(Links.support)\n  case .faq:\n    break\n  }\n}\n' \
  App/Links.swift 'enum Links {\n  static let support = URL(string: "mailto:help@acme.example.io")!\n}\n'
dw_case "df-6 a DELETE method passed through an API client helper is not a proven send" fire \
  App/AccountViewModel.swift 'final class AccountViewModel {\n  private let api: APIClient\n  var user: User?\n  func deleteAccount() async {\n    do {\n      try await api.deleteUser(id: user?.id ?? "")\n    } catch {\n      showError = true\n    }\n  }\n}\n' \
  App/APIClient.swift 'final class APIClient {\n  func deleteUser(id: String) async throws {\n    try await send(path: "/users/" + id, method: "DELETE")\n  }\n  func send(path: String, method: String) async throws {\n    _ = try await URLSession.shared.data(for: URLRequest(url: base))\n  }\n}\n' \
  App/SupportView.swift 'let contact = Link("Contact us", destination: URL(string: "mailto:help@acme.example.io")!)\n' \
  App/Layout.swift 'func relayout(_ old: [NSLayoutConstraint]) { NSLayoutConstraint.deactivate(old) }\n' \
  App/DeleteButton.swift 'let deleteButton = Button("Delete") { Task { await vm.deleteAccount() } }\n'
dw_case "df-7 a Kotlin deletion through a repository ignores a sensor deactivate" quiet \
  App/Account.kt 'suspend fun deleteAccount() = repo.delete(userId)\n' \
  App/Repo.kt 'class Repo(private val api: Api) {\n  suspend fun delete(id: String) = api.deleteUser(id)\n}\n' \
  App/Api.kt 'interface Api {\n  @DELETE("users/{id}")\n  suspend fun deleteUser(@Path("id") id: String)\n}\n' \
  App/Sensor.kt 'fun onPause() { sensor.deactivate() }\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
dw_case "df-8 a TypeScript deletion that opens a mailto constant is flagged" fire \
  App/account.ts 'export async function deleteAccount() {\n  await accountApi.remove();\n}\n' \
  App/api.ts 'export const accountApi = {\n  remove: () => Linking.openURL(SUPPORT_MAIL),\n};\n' \
  App/links.ts 'export const SUPPORT_MAIL = "mailto:help@acme.example.io";\n'
dw_case "df-9 a plain real deletion stays quiet" quiet \
  App/Account.swift 'func deleteAccount() async throws {\n  try await api.delete("/users/me")\n  try await session.signOut()\n}\n'
# The follower itself, not the fallback. Its verdict is WEAK, CLEAN, or UNSURE, which sends the check back to any match.
fl_case() {  # name expected-verdict file content [file content ...]
  local name="$1" want="$2" D got; shift 2; D="$(mktemp -d)"; mkdir -p "$D/App"
  while [ "$#" -ge 2 ]; do mkdir -p "$(dirname "$D/$1")"; printf '%b' "$2" > "$D/$1"; shift 2; done
  find "$D" -type f > "$D.list"
  got="$(python3 -c "$(sed -n "/<<'DELPY'/,/^DELPY/p" "$HERE/app-store-compliance-guard.sh" | sed '1d;$d')" "$D.list" 2>&1 | head -1 | sed "s|$D/||" | tr '\t' ' ')"
  [ "$got" = "$want" ] && ok "$name" || bad "$name (got: $got)"
  rm -rf "$D" "$D.list"
}
fl_case "fl-1 a one line Java method body is followed" "WEAK App/S.java 2" \
  App/Acct.java 'class A {\n  void deleteAccount() {\n    svc.remove();\n  }\n}\n' \
  App/S.java 'class Svc {\n  void remove() { currentUser.deactivate(); }\n}\n'
dw_case "fl-1 a one line Java method body is flagged" fire \
  App/Acct.java 'class A {\n  void deleteAccount() {\n    svc.remove();\n  }\n}\n' \
  App/S.java 'class Svc {\n  void remove() { currentUser.deactivate(); }\n}\n'
fl_case "fl-1b a one line TypeScript class method is followed" "WEAK App/s.ts 2" \
  App/a.ts 'class A {\n  async deleteAccount() {\n    await svc.remove();\n  }\n}\n' \
  App/s.ts 'class Svc {\n  async remove() { await currentUser.deactivate(); }\n}\n'
fl_case "fl-2 an Allman brace method is followed" "WEAK App/S.java 5" \
  App/Acct.java 'class A {\n  void deleteAccount() {\n    svc.remove();\n  }\n}\n' \
  App/S.java 'class Svc\n{\n  public void remove()\n  {\n    currentUser.deactivate();\n  }\n}\n'
dw_case "fl-2 an Allman brace method is flagged" fire \
  App/Acct.java 'class A {\n  void deleteAccount() {\n    svc.remove();\n  }\n}\n' \
  App/S.java 'class Svc\n{\n  public void remove()\n  {\n    currentUser.deactivate();\n  }\n}\n'
fl_case "fl-2b an Allman C# deletion is anchored and followed" "WEAK App/S.cs 5" \
  App/Acct.cs 'class A\n{\n  public void deleteAccount()\n  {\n    svc.remove();\n  }\n}\n' \
  App/S.cs 'class Svc\n{\n  public void remove()\n  {\n    currentUser.deactivate();\n  }\n}\n'
fl_case "fl-3 a Kotlin extension function is followed" "WEAK App/R.kt 1" \
  App/Vm.kt 'class Vm {\n  suspend fun deleteAccount() {\n    repo.close()\n  }\n}\n' \
  App/R.kt 'suspend fun UserRepo.close() { api.deactivate(uid) }\n'
dw_case "fl-3 a Kotlin extension function is flagged" fire \
  App/Vm.kt 'class Vm {\n  suspend fun deleteAccount() {\n    repo.close()\n  }\n}\n' \
  App/R.kt 'suspend fun UserRepo.close() { api.deactivate(uid) }\n'
fl_case "fl-4 a member call named open is followed" "WEAK App/Sup.swift 2" \
  App/S.swift 'func deleteAccount() { Support.open() }\n' \
  App/Sup.swift 'enum Support {\n  static func open() { UIApplication.shared.open(URL(string: "mailto:help@acme.io")!) }\n}\n'
dw_case "fl-4 a member call named open is flagged" fire \
  App/S.swift 'func deleteAccount() { Support.open() }\n' \
  App/Sup.swift 'enum Support {\n  static func open() { UIApplication.shared.open(URL(string: "mailto:help@acme.io")!) }\n}\n'
fl_case "fl-a a called name with no definition is unsure" "UNSURE" \
  App/S.swift 'func deleteAccount() { svc.wipe() }\n' \
  App/Sup.swift 'let support = URL(string: "mailto:help@acme.io")\n'
dw_case "fl-a a called name with no definition falls back and reports" fire \
  App/S.swift 'func deleteAccount() { svc.wipe() }\n' \
  App/Sup.swift 'let support = URL(string: "mailto:help@acme.io")\n'
fl_case "fl-a2 an API client method with no definition is unsure" "UNSURE" \
  App/Account.kt 'suspend fun deleteAccount() = repo.delete(userId)\n' \
  App/Repo.kt 'class Repo(private val api: Api) {\n  suspend fun delete(id: String) = api.deleteUser(id)\n}\n'
fl_case "fl-a3 constructing an app type whose file holds a mailto is weak" "WEAK App/D.swift 2" \
  App/S.swift 'func deleteAccount() { present(DeleteAccountView()) }\n' \
  App/D.swift 'struct DeleteAccountView {\n  let mail = URL(string: "mailto:help@acme.io")!\n}\n'
fl_case "fl-d a method handed to an app helper that drops it is not a proven deletion" "UNSURE" \
  App/Acct.swift 'func deleteAccount() async throws {\n  let url = URL(string: base + "/users/me")!\n  try await api.send(url, method: "DELETE")\n}\n' \
  App/Api.swift 'final class Api {\n  func send(_ u: URL, method: String) async throws {\n    _ = try await URLSession.shared.data(for: URLRequest(url: u))\n  }\n}\n' \
  App/SupportView.swift 'struct SupportView {\n  let url = URL(string: "mailto:help@acme.io")!\n}\n' \
  App/DeleteButton.swift 'let deleteButton = Button("Delete") { deleteAccount() }\n'
dw_case "fl-d a method handed to an app helper that drops it still reports" fire \
  App/Acct.swift 'func deleteAccount() async throws {\n  let url = URL(string: base + "/users/me")!\n  try await api.send(url, method: "DELETE")\n}\n' \
  App/Api.swift 'final class Api {\n  func send(_ u: URL, method: String) async throws {\n    _ = try await URLSession.shared.data(for: URLRequest(url: u))\n  }\n}\n' \
  App/SupportView.swift 'struct SupportView {\n  let url = URL(string: "mailto:help@acme.io")!\n}\n' \
  App/DeleteButton.swift 'let deleteButton = Button("Delete") { deleteAccount() }\n'
fl_case "fl-d2 a name used before a later local is still followed" "WEAK App/L.swift 2" \
  App/Acct.swift 'final class A {\n  func deleteAccount() {\n    UIApplication.shared.open(url)\n    let url = 1\n  }\n}\n' \
  App/L.swift 'struct L {\n  let url = URL(string: "mailto:help@acme.io")!\n}\n'
fl_case "fl-df4 the follower reports the closure it cannot follow" "UNSURE" \
  App/V.swift 'struct V {\n  var onDelete: (() -> Void)?\n  func deleteAccount() { onDelete?() }\n}\n' \
  App/Support.swift 'let support = URL(string: "mailto:help@acme.example.io")\n'
fl_case "fl-df5 the follower reaches the mailto from the deletion switch arm" "WEAK App/Links.swift 2" \
  App/Router.swift 'enum Route { case deleteAccount, faq }\nfunc go(_ r: Route) {\n  switch r {\n  case .deleteAccount:\n    UIApplication.shared.open(Links.support)\n  case .faq:\n    break\n  }\n}\n' \
  App/Links.swift 'enum Links {\n  static let support = URL(string: "mailto:help@acme.example.io")!\n}\n'

# Evidence. A deletion is called clean only when the code it reaches makes a real deletion call and nothing weak.
dw_case "ev-1 a Swift local that reads a mailto member in another file is flagged" fire \
  App/Settings.swift 'func deleteAccount() {\n  guard let support = Links.support else { return }\n  UIApplication.shared.open(support)\n}\n' \
  App/Links.swift 'enum Links {\n  static let support = URL(string: "mailto:help@x.io")\n}\n'
fl_case "ev-1b the follower chases the member a same named local reads" "WEAK App/Links.swift 2" \
  App/Settings.swift 'func deleteAccount() {\n  api.delete("/users/me")\n  guard let support = Links.support else { return }\n  UIApplication.shared.open(support)\n}\n' \
  App/Links.swift 'enum Links {\n  static let support = URL(string: "mailto:help@x.io")\n}\n'
dw_case "ev-2 a TypeScript constructor parameter closure is not a definition" fire \
  App/controller.ts 'export class Controller {\n  constructor(private onDelete: () => void) {}\n  async deleteAccount() {\n    this.onDelete();\n  }\n}\n' \
  App/app.ts 'const c = new Controller(() => Linking.openURL("mailto:help@x.io"));\n'
fl_case "ev-2b a constructor parameter closure is unsure even with a real deletion" "UNSURE" \
  App/controller.ts 'export class Controller {\n  constructor(private onDelete: () => void) {}\n  async deleteAccount() {\n    await api.delete("/users/me");\n    this.onDelete();\n  }\n}\n' \
  App/app.ts 'const c = new Controller(() => Linking.openURL("mailto:help@x.io"));\n'
dw_case "ev-3 a SwiftUI flag that opens a contact sheet is flagged" fire \
  App/Account.swift 'struct AccountView: View {\n  @State private var showContact = false\n  var body: some View {\n    Button("Delete") { deleteAccount() }\n      .sheet(isPresented: $showContact) { ContactSheet() }\n  }\n  func deleteAccount() {\n    showContact = true\n  }\n}\n' \
  App/ContactSheet.swift 'struct ContactSheet: View {\n  var body: some View {\n    Link("Email us", destination: URL(string: "mailto:help@x.io")!)\n  }\n}\n'
dw_case "ev-4 a Kotlin navigation to a support screen is flagged" fire \
  App/Account.kt 'fun deleteAccount() {\n  nav.navigate(Screen.Support)\n}\n' \
  App/Router.kt 'fun route(s: Screen) {\n  when (s) {\n    Screen.Support -> startMail("mailto:help@x.io")\n  }\n}\n'
dw_case "ev-5 a React Native navigation to a contact screen is flagged" fire \
  App/Account.tsx 'export const deleteAccount = () => navigation.navigate(\047Contact\047);\n' \
  App/Contact.tsx 'export default function Contact() {\n  return <Button onPress={() => Linking.openURL("mailto:help@x.io")} title="Mail" />;\n}\n'
fl_case "ev-6 a deletion with no real deletion call is unsure" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  session.signOut()\n  showContact = true\n}\nfunc signOut() {}\n'
fl_case "ev-7 a Firebase user delete is a real deletion" "CLEAN" \
  App/S.swift 'func deleteAccount() async throws {\n  try await currentUser.delete()\n}\n' \
  App/DeleteButton.swift 'let deleteButton = Button("Delete") { deleteAccount() }\n'
fl_case "ev-8 a closure property declaration is unsure" "UNSURE" \
  App/a.ts 'let onDelete: () => void;\nexport async function deleteAccount() {\n  await api.delete("/users/me");\n  onDelete();\n}\n'
fl_case "ev-9 a mailto bound on an assignment the deletion reads is weak" "WEAK App/Config.swift 1" \
  App/Settings.swift 'func deleteAccount() {\n  api.delete("/users/me")\n  UIApplication.shared.open(contact)\n}\n' \
  App/Config.swift 'func setup() { Config.shared.contact = URL(string: "mailto:help@acme.io") }\n'
fl_case "ev-10 a deletion string with no deleting function is unsure" "UNSURE" \
  App/S.swift 'Button("delete account") { api.delete("/users/me") }\n'
fl_case "ev-11 a layout constraint deactivate the deletion reaches is not weak" "CLEAN" \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/me")\n  relayout()\n}\n' \
  App/L.swift 'func relayout() { NSLayoutConstraint.deactivate(old) }\n' \
  App/DeleteButton.swift 'let deleteButton = Button("Delete") { deleteAccount() }\n'
fl_case "ev-12 constructing an app class with a primary constructor is unsure" "UNSURE" \
  App/Account.kt 'fun deleteAccount() {\n  Helper(ctx).run()\n}\n' \
  App/Helper.kt 'class Helper(private val c: Ctx) {\n  fun run() { api.delete("/users/me") }\n}\n'
fl_case "ev-13 an unclosed deleting function is unsure" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/me")\n'
fl_case "ev-14 an unclosed callee is unsure" "UNSURE" \
  App/S.swift 'func deleteAccount() { svc.wipe() }\n' \
  App/W.swift 'func wipe() {\n  api.delete("/users/me")\n'
fl_case "ev-15 a React hook call needs no definition" "CLEAN" \
  App/a.ts 'export const deleteAccount = async () => {\n  const nav = useNavigation();\n  await api.delete("/users/me");\n  nav.goBack();\n};\n' \
  App/DeleteButton.tsx 'export const DeleteButton = () => <button onClick={deleteAccount}>Delete</button>;\n' \
  App/App.tsx 'export default function App() {\n  return <DeleteButton />;\n}\n'
fl_case "ev-16 constructing an app view whose file holds a mailto is weak" "WEAK App/C.swift 2" \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/me")\n  let s = ContactSheet()\n}\n' \
  App/C.swift 'struct ContactSheet {\n  let mail = URL(string: "mailto:help@acme.io")!\n}\n'
fl_case "ev-17 a Retrofit annotation above the called method is a real deletion" "CLEAN" \
  App/Account.kt 'suspend fun deleteAccount() = repo.delete(userId)\n' \
  App/Repo.kt 'class Repo(private val api: Api) {\n  suspend fun delete(id: String) = api.deleteUser(id)\n}\n' \
  App/Api.kt 'interface Api {\n  @DELETE("users/{id}")\n  suspend fun deleteUser(@Path("id") id: String)\n}\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
fl_case "ev-18 a POST to an account delete path is a real deletion" "CLEAN" \
  App/S.swift 'func deleteAccount() async throws {\n  try await api.post("/account/delete")\n}\n' \
  App/DeleteButton.swift 'let deleteButton = Button("Delete") { deleteAccount() }\n'
fl_case "ev-19 a commented out deletion call is not evidence" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  // api.delete("/users/me")\n  log()\n}\nfunc log() {}\n'
fl_case "ev-20 an unclosed deletion switch arm is unsure" "UNSURE" \
  App/R.swift 'func go(_ r: Route) {\n  switch r {\n  case .deleteAccount:\n    api.delete("/users/me")\n'
EV21="$(python3 -c 'print("var a=1;" * 3000 + "function wipe(){api.delete(" + chr(34) + "/users/me" + chr(34) + ")}")')"
fl_case "ev-21 a callee in a minified file is not followed" "UNSURE" \
  App/a.ts 'export async function deleteAccount() {\n  await svc.wipe();\n}\n' \
  App/bundle.js "$EV21"
# A 2 MB minified single line file costs the follower no more than a few seconds over the check without it.
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist/>' > "$D/App/Info.plist"
python3 -c 'print("function deleteAccount(){svc.wipe()};" + "x(1);a.b(c)(d);" * 150000)' > "$D/App/bundle.js"
now() { python3 -c 'import time; print(time.time())'; }
t0="$(now)"; bash "$GUARD" "$D" >/dev/null 2>&1; t1="$(now)"
sed 's/deleteAccount/keepAccount/' "$D/App/bundle.js" > "$D/b" && mv "$D/b" "$D/App/bundle.js"
t2="$(now)"; bash "$GUARD" "$D" >/dev/null 2>&1; t3="$(now)"
python3 -c "import sys; sys.exit(0 if ($t1 - $t0) - ($t3 - $t2) < 5 else 1)" && ok "ev-22 a 2 MB single line file does not slow the deletion follower" || bad "ev-22 a 2 MB single line file does not slow the deletion follower"
rm -rf "$D"

# Evidence must delete the account itself. A keychain, cache, photo, device or token delete is not account removal.
dw_case "ad-1 a keychain delete before a support sheet is flagged" fire \
  App/Account.swift 'struct AccountView: View {\n  @State private var showSupport = false\n  var body: some View {\n    Button("Delete") { deleteAccount() }\n      .sheet(isPresented: $showSupport) { SupportSheet() }\n  }\n  func deleteAccount() {\n    keychain.delete("authToken")\n    showSupport = true\n  }\n}\n' \
  App/SupportSheet.swift 'struct SupportSheet: View {\n  var body: some View {\n    Link("Email us", destination: URL(string: "mailto:help@x.io")!)\n  }\n}\n'
dw_case "ad-2 a cache path delete is not account removal" fire \
  App/S.swift 'func deleteAccount() {\n  cache.delete("/tmp/cache")\n  showContact = true\n}\n' \
  App/C.swift 'let contact = URL(string: "mailto:help@x.io")!\n'
dw_case "ad-3 a Retrofit photo delete before a support screen is flagged" fire \
  App/Account.kt 'fun deleteAccount() {\n  api.removePhoto(id)\n  nav.navigate(Screen.Support)\n}\n' \
  App/Api.kt 'interface Api {\n  @DELETE("photos/{id}")\n  suspend fun removePhoto(@Path("id") id: String)\n}\n' \
  App/Router.kt 'fun route(s: Screen) {\n  when (s) {\n    Screen.Support -> startMail("mailto:help@x.io")\n  }\n}\n'
dw_case "ad-4 a React Native device delete before a contact screen is flagged" fire \
  App/Account.tsx 'export const deleteAccount = async () => {\n  await api.delete("/devices/123");\n  navigation.navigate(\047Contact\047);\n};\n' \
  App/Contact.tsx 'export default function Contact() {\n  return <Button onPress={() => Linking.openURL("mailto:help@x.io")} title="Mail" />;\n}\n'
dw_case "ad-5 a POST that deletes a sub resource of the user is flagged" fire \
  App/S.swift 'func deleteAccount() async throws {\n  try await api.post("/user/notifications/delete")\n  showContact = true\n}\n' \
  App/C.swift 'let contact = URL(string: "mailto:help@x.io")!\n'
dw_case "ad-6 a push token delete plus an inactive status patch is flagged" fire \
  App/S.swift 'func deleteAccount() async throws {\n  try await api.delete("/tokens/push")\n  try await api.patch("/users/me", status: inactive)\n  showContact = true\n}\n' \
  App/C.swift 'let contact = URL(string: "mailto:help@x.io")!\n'
dw_case "ad-7 a block commented deletion call is not evidence" fire \
  App/S.swift 'func deleteAccount() {\n  /* api.delete("/users/me") */\n  showContact = true\n}\n' \
  App/C.swift 'let contact = URL(string: "mailto:help@x.io")!\n'
dw_case "ad-8 a multi line block comment stub is not evidence" fire \
  App/S.swift 'func deleteAccount() {\n  /* TODO wire this up\n  api.delete("/users/me")\n  */\n  showContact = true\n}\n' \
  App/C.swift 'let contact = URL(string: "mailto:help@x.io")!\n'
dw_case "ad-9 a nested Swift block comment is not evidence" fire \
  App/S.swift 'func deleteAccount() {\n  /* outer /* inner */\n  api.delete("/users/me")\n  */\n  showContact = true\n}\n' \
  App/C.swift 'let contact = URL(string: "mailto:help@x.io")!\n'
dw_case "ad-10 a DELETE on the current user clears an unrelated support link" quiet \
  App/S.swift 'func deleteAccount() async throws {\n  try await api.delete("/users/me")\n}\n' \
  App/C.swift 'let contact = URL(string: "mailto:help@x.io")!\n' \
  App/DeleteButton.swift 'let deleteButton = Button("Delete") { deleteAccount() }\n'
dw_case "ad-11 a Retrofit DELETE on users by id clears an unrelated support link" quiet \
  App/Account.kt 'suspend fun deleteAccount() = api.deleteUser(userId)\n' \
  App/Api.kt 'interface Api {\n  @DELETE("users/{id}")\n  suspend fun deleteUser(@Path("id") id: String)\n}\n' \
  App/C.kt 'val contact = "mailto:help@x.io"\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
dw_case "ad-12 a POST to the account delete path clears an unrelated support link" quiet \
  App/S.swift 'func deleteAccount() async throws {\n  try await api.post("/account/delete")\n}\n' \
  App/C.swift 'let contact = URL(string: "mailto:help@x.io")!\n' \
  App/DeleteButton.swift 'let deleteButton = Button("Delete") { deleteAccount() }\n'
dw_case "ad-13 a Firebase current user delete clears an unrelated support link" quiet \
  App/S.swift 'func deleteAccount() async throws {\n  try await currentUser.delete()\n}\n' \
  App/C.swift 'let contact = URL(string: "mailto:help@x.io")!\n' \
  App/DeleteButton.swift 'let deleteButton = Button("Delete") { deleteAccount() }\n'
dw_case "ad-14 a string holding a comment opener does not hide the deletion" quiet \
  App/S.swift 'func deleteAccount() async throws {\n  let note = "a /* b"\n  try await api.delete("/users/me")\n}\n' \
  App/C.swift 'let contact = URL(string: "mailto:help@x.io")!\n' \
  App/DeleteButton.swift 'let deleteButton = Button("Delete") { deleteAccount() }\n'
dw_case "ad-15 a fetch with method DELETE on the current user clears a support link" quiet \
  App/a.ts 'export async function deleteAccount() {\n  await fetch(`${API}/users/me`, { method: "DELETE" });\n}\n' \
  App/c.ts 'export const C = "mailto:help@x.io";\n' \
  App/DeleteButton.tsx 'export const DeleteButton = () => <button onClick={deleteAccount}>Delete</button>;\n' \
  App/App.tsx 'export default function App() {\n  return <DeleteButton />;\n}\n'
fl_case "ad-16 a keychain delete is not a real deletion" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  keychain.delete("authToken")\n}\n'
fl_case "ad-17 a block commented deletion is not a real deletion" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  /* api.delete("/users/me") */\n  log()\n}\nfunc log() {}\n'
fl_case "ad-18 a DELETE on the current user is a real deletion" "CLEAN" \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/me")\n}\n' \
  App/DeleteButton.swift 'let deleteButton = Button("Delete") { deleteAccount() }\n'

# Round 5. CLEAN needs a used entry point, a resolved value for every constant it reads, and a path that is the signed in account.
BTN="App/DeleteButton.swift"; BTNC='let deleteButton = Button("Delete") { deleteAccount() }\n'
fl_case "en-1 a deletion nothing calls is unsure" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/me")\n}\n'
dw_case "en-1 a deletion nothing calls does not clear a support link" fire \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/me")\n}\n' \
  App/C.swift 'let contact = URL(string: "mailto:help@x.io")!\n'
fl_case "en-2 a deletion called only from a test is unsure" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/me")\n}\n' \
  AppTests/AccountTests.swift 'func testDelete() { deleteAccount() }\n'
fl_case "en-3 an interface signature, an import and an export are not uses" "UNSURE" \
  App/a.ts 'interface Account {\n  deleteAccount(): Promise<void>;\n}\nexport async function deleteAccount() {\n  await api.delete("/users/me");\n}\n' \
  App/b.ts 'import { deleteAccount } from "./a";\nexport { deleteAccount };\n'
fl_case "en-4 a deletion button whose else branch opens a mailto is weak" "WEAK App/Links.swift 2" \
  App/V.swift 'struct V: View {\n  var body: some View {\n    if config.selfServe {\n      Button("Delete") { deleteAccount() }\n    } else {\n      Button("Delete") { UIApplication.shared.open(Links.privacyMail) }\n    }\n  }\n  func deleteAccount() {\n    api.delete("/users/me")\n  }\n}\n' \
  App/Links.swift 'enum Links {\n  static let privacyMail = URL(string: "mailto:privacy@x.io")!\n}\n'
dw_case "en-4 a deletion button whose else branch opens a mailto is flagged" fire \
  App/V.swift 'struct V: View {\n  var body: some View {\n    if config.selfServe {\n      Button("Delete") { deleteAccount() }\n    } else {\n      Button("Delete") { UIApplication.shared.open(Links.privacyMail) }\n    }\n  }\n  func deleteAccount() {\n    api.delete("/users/me")\n  }\n}\n' \
  App/Links.swift 'enum Links {\n  static let privacyMail = URL(string: "mailto:privacy@x.io")!\n}\n'
fl_case "en-5 a Kotlin when arm next to the deletion arm is followed" "WEAK App/L.kt 2" \
  App/A.kt 'fun onRow(r: Row) {\n  when (r) {\n    Row.Delete -> {\n      vm.deleteAccount()\n    }\n    else -> {\n      openMail(Links.privacy)\n    }\n  }\n}\nfun openMail(u: String) {}\n' \
  App/VM.kt 'class VM {\n  fun deleteAccount() {\n    api.delete("/users/me")\n  }\n}\n' \
  App/L.kt 'object Links {\n  const val privacy = "mailto:privacy@x.io"\n}\n'
fl_case "en-6 an else branch inside the deletion that opens a mailto is weak" "WEAK App/Links.swift 2" \
  App/S.swift 'func deleteAccount() {\n  if config.selfServe {\n    api.delete("/users/me")\n  } else {\n    UIApplication.shared.open(Links.privacyMail)\n  }\n}\n' \
  App/Links.swift 'enum Links {\n  static let privacyMail = URL(string: "mailto:privacy@x.io")!\n}\n' \
  "$BTN" "$BTNC"
fl_case "mc-1 a constant whose value sits on the next line is read" "WEAK App/Links.swift 3" \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/me")\n  UIApplication.shared.open(Links.privacyMail)\n}\n' \
  App/Links.swift 'enum Links {\n  static let privacyMail =\n    URL(string: "mailto:privacy@x.io")!\n}\n' \
  "$BTN" "$BTNC"
dw_case "mc-1 a constant whose value sits on the next line is flagged" fire \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/me")\n  UIApplication.shared.open(Links.privacyMail)\n}\n' \
  App/Links.swift 'enum Links {\n  static let privacyMail =\n    URL(string: "mailto:privacy@x.io")!\n}\n' \
  "$BTN" "$BTNC"
fl_case "mc-2 a Kotlin val read through a getter is read" "WEAK App/L.kt 3" \
  App/A.kt 'fun deleteAccount() {\n  api.delete("/users/me")\n  openMail(Links.privacy)\n}\nfun openMail(u: String) {}\n' \
  App/L.kt 'object Links {\n  val privacy: String\n    get() = "mailto:privacy@x.io"\n}\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
fl_case "mc-3 a TypeScript constant whose value sits on the next line is read" "WEAK App/l.ts 2" \
  App/a.ts 'export async function deleteAccount() {\n  await api.delete("/users/me");\n  await Linking.openURL(PRIVACY_MAIL);\n}\n' \
  App/l.ts 'export const PRIVACY_MAIL =\n  "mailto:privacy@x.io";\n' \
  App/DeleteButton.tsx 'export const DeleteButton = () => <button onClick={deleteAccount}>Delete</button>;\n'
fl_case "mc-4 a constant with no value to read is unsure" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/me")\n  UIApplication.shared.open(Links.privacyMail)\n}\n' \
  App/Links.swift 'enum Links {\n  static let privacyMail =' \
  "$BTN" "$BTNC"
fl_case "rs-1 a delete on a device, session or push token under me is unsure" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  api.delete("/devices/me")\n  api.delete("/sessions/me")\n  api.delete("/push-tokens/me")\n}\n' \
  "$BTN" "$BTNC"
dw_case "rs-1 a delete on a device under me does not clear a support link" fire \
  App/S.swift 'func deleteAccount() {\n  api.delete("/devices/me")\n}\n' \
  App/C.swift 'let contact = URL(string: "mailto:help@x.io")!\n' \
  "$BTN" "$BTNC"
fl_case "rs-2 a delete on another user by id is unsure" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/" + friendId)\n}\n' \
  "$BTN" "$BTNC"
dw_case "rs-2 a delete on another user by id does not clear a support link" fire \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/" + friendId)\n}\n' \
  App/C.swift 'let contact = URL(string: "mailto:help@x.io")!\n' \
  "$BTN" "$BTNC"
fl_case "rs-3 a users id path reached only with a friend id is unsure" "UNSURE" \
  App/Account.kt 'suspend fun deleteAccount() = api.deleteUser(friend.id)\n' \
  App/Api.kt 'interface Api {\n  @DELETE("users/{id}")\n  suspend fun deleteUser(@Path("id") id: String)\n}\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
fl_case "rs-4 a delete on the signed in user under an api version prefix is a real deletion" "CLEAN" \
  App/S.swift 'func deleteAccount() {\n  api.delete("https://x.io/api/v1/users/me")\n  api.delete("/users/" + userId)\n}\n' \
  "$BTN" "$BTNC"
for pfx in "https://x.io/api" "https://x.io/rest" "https://x.io/v2"; do
  fl_case "rs-4b a delete on the signed in user under $pfx alone is a real deletion" "CLEAN" \
    App/S.swift 'func deleteAccount() {\n  api.delete("'"$pfx"'/users/me")\n}\n' \
    "$BTN" "$BTNC"
done
fl_case "rs-5 a delete only under #if DEBUG is unsure" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n#if DEBUG\n  api.delete("/users/me")\n#endif\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-6 a delete only in a nested helper nothing calls is unsure" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  func wipe() {\n    api.delete("/users/me")\n  }\n  print("bye")\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-6b a delete in a nested helper the deletion calls is a real deletion" "CLEAN" \
  App/S.swift 'func deleteAccount() {\n  func wipe() {\n    api.delete("/users/me")\n  }\n  wipe()\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-7 a deletion call inside a string is unsure" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  print("currentUser.delete()")\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-8 a DELETE request that is never sent is unsure" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  var req = URLRequest(url: URL(string: "https://api.x.io/users/me")!)\n  req.httpMethod = "DELETE"\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-9 a same named method on another type gives no proof" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  Keychain.delete("session")\n}\n' \
  App/Old.swift 'enum OldApi {\n  static func delete(_ p: String) {\n    api.delete("/users/me")\n  }\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-9b a same named method on a variable typed as another type gives no proof" "UNSURE" \
  App/S.swift 'let keychain = Keychain()\nfunc deleteAccount() {\n  keychain.delete("session")\n}\n' \
  App/Old.swift 'enum OldApi {\n  static func delete(_ p: String) {\n    api.delete("/users/me")\n  }\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-9c the method on the type the call names gives proof" "CLEAN" \
  App/S.swift 'func deleteAccount() {\n  OldApi.delete("session")\n}\n' \
  App/Old.swift 'enum OldApi {\n  static func delete(_ p: String) {\n    api.delete("/users/me")\n  }\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-10 naming the signed in user does not clear deleting another user by id" "UNSURE" \
  App/Account.kt 'suspend fun deleteAccount() {\n  val userId = auth.uid\n  api.deleteUser(friend.id)\n}\n' \
  App/Api.kt 'interface Api {\n  @DELETE("users/{id}")\n  suspend fun deleteUser(@Path("id") id: String)\n}\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
fl_case "rs-10b passing the signed in user id deletes the account" "CLEAN" \
  App/Account.kt 'suspend fun deleteAccount() {\n  api.deleteUser(auth.uid)\n}\n' \
  App/Api.kt 'interface Api {\n  @DELETE("users/{id}")\n  suspend fun deleteUser(@Path("id") id: String)\n}\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
fl_case "rs-10c an id the caller never passed in is not the signed in user" "UNSURE" \
  App/Account.kt 'suspend fun deleteAccount() = repo.wipe(userId)\n' \
  App/Repo.kt 'class Repo(private val api: Api) {\n  suspend fun wipe(id: String) {\n    val other = friend.id\n    api.deleteUser(other)\n  }\n}\n' \
  App/Api.kt 'interface Api {\n  @DELETE("users/{id}")\n  suspend fun deleteUser(@Path("id") id: String)\n}\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
fl_case "rs-11 a stored function reference nothing calls is unsure" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  try await api.delete("/users/me")\n}\n' \
  App/H.swift 'let deleteHandler = deleteAccount\n'
fl_case "rs-11b a function handed to a control is a use" "CLEAN" \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/me")\n}\n' \
  App/H.swift 'let deleteButton = Button("Delete", action: deleteAccount)\n'
fl_case "rs-13 an unused deleteAccount variant gives no proof for a reachable stub" "UNSURE" \
  App/Account.swift 'func deleteAccount() {\n  print("Account deletion unavailable")\n}\n' \
  App/Legacy.swift 'func deleteAccountLegacy() {\n  api.delete("/users/me")\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-14 a stored reference does not make an uncalled helper reachable" "UNSURE" \
  App/R.swift '@main\nstruct DemoApp: App {\n  var body: some Scene { WindowGroup { RootView() } }\n}\n' \
  App/Root.swift 'struct RootView: View {\n  var body: some View {\n    let unused = legacyWipe\n    Text("Home")\n  }\n}\n' \
  App/Wipe.swift 'func legacyWipe() {\n  deleteAccount()\n}\n' \
  App/Account.swift 'func deleteAccount() {\n  api.delete("/users/me")\n}\n'
fl_case "rs-15 a send word in a log string does not send the request" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  var req = URLRequest(url: URL(string: "https://api.x.io/users/me")!)\n  req.httpMethod = "DELETE"\n  print("URLSession")\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-15b a data task that is never resumed does not send the request" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  var req = URLRequest(url: URL(string: "https://api.x.io/users/me")!)\n  req.httpMethod = "DELETE"\n  _ = URLSession.shared.dataTask(with: req)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-15c a resumed data task sends the request" "CLEAN" \
  App/S.swift 'func deleteAccount() {\n  var req = URLRequest(url: URL(string: "https://api.x.io/users/me")!)\n  req.httpMethod = "DELETE"\n  URLSession.shared.dataTask(with: req).resume()\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-15d a built JS Request nobody fetches does not send" "UNSURE" \
  App/account.ts 'export function deleteAccount() {\n  const request = new Request("https://api.x.io/users/me", { method: "DELETE" });\n}\n' \
  App/App.tsx 'export default function App() {\n  return <Button title="Delete" onPress={() => deleteAccount()} />;\n}\n'
fl_case "rs-16 the signed in id beside another id is not proof" "UNSURE" \
  App/Account.kt 'suspend fun deleteAccount() {\n  api.deleteUser(friend.id, auth.uid)\n}\n' \
  App/Api.kt 'interface Api {\n  @DELETE("users/{id}")\n  suspend fun deleteUser(@Path("id") id: String, @Header("X-Actor") actor: String)\n}\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
fl_case "rs-16b a signed in id passed only in a function nothing calls is not proof" "UNSURE" \
  App/Account.kt 'suspend fun deleteAccount() {\n  api.deleteUser(friend.id)\n}\nsuspend fun oldWipe() {\n  api.deleteUser(auth.uid)\n}\n' \
  App/Api.kt 'interface Api {\n  @DELETE("users/{id}")\n  suspend fun deleteUser(@Path("id") id: String)\n}\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
fl_case "rs-16c the signed in id elsewhere on the line is not the argument" "UNSURE" \
  App/Account.kt 'suspend fun deleteAccount() {\n  api.deleteUser(friend.id); println(auth.uid)\n}\n' \
  App/Api.kt 'interface Api {\n  @DELETE("users/{id}")\n  suspend fun deleteUser(@Path("id") id: String)\n}\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
fl_case "rs-16d the signed in id elsewhere on the line does not stand in for the argument" "UNSURE" \
  App/Account.kt 'suspend fun deleteAccount() {\n  val target = friend.id\n  api.deleteUser(target); println(auth.uid)\n}\n' \
  App/Api.kt 'interface Api {\n  @DELETE("users/{id}")\n  suspend fun deleteUser(@Path("id") id: String)\n}\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
fl_case "rs-17 a Supabase admin delete of another user is not proof" "UNSURE" \
  App/account.ts 'export async function deleteAccount() {\n  await supabase.auth.admin.deleteUser(friend.id);\n}\n' \
  App/App.tsx 'export default function App() {\n  return <Button title="Delete" onPress={() => deleteAccount()} />;\n}\n'
fl_case "rs-17b a Supabase admin delete of the signed in user is a real deletion" "CLEAN" \
  App/account.ts 'export async function deleteAccount() {\n  await supabase.auth.admin.deleteUser(user.id);\n}\n' \
  App/App.tsx 'export default function App() {\n  return <Button title="Delete" onPress={() => deleteAccount()} />;\n}\n'
D="$(mktemp -d)"; mkdir -p "$D/App"
python3 -c '
import sys
d = sys.argv[1]
body = "func deleteAccount() {\n  api.delete(" + chr(34) + "/users/me" + chr(34) + ")\n}\n" + "".join("let c%d = %d\n" % (i, i) for i in range(6000))
open(d + "/App/A.swift", "w").write(body)
open(d + "/App/B.swift", "w").write("let deleteButton = Button(" + chr(34) + "Delete" + chr(34) + ") { deleteAccount() }\n")
' "$D"
find "$D" -type f > "$D.list"
t0="$(python3 -c 'import time; print(time.time())')"
got="$(python3 -c "$(sed -n "/<<'DELPY'/,/^DELPY/p" "$HERE/app-store-compliance-guard.sh" | sed '1d;$d')" "$D.list" 2>&1 | head -1)"
t1="$(python3 -c 'import time; print(time.time())')"
[ "$got" = CLEAN ] && python3 -c "import sys; sys.exit(0 if ($t1 - $t0) < 4 else 1)" && ok "rs-18 a file of 6000 declarations is followed in under 4 seconds" || bad "rs-18 a file of 6000 declarations is followed in under 4 seconds (got: $got)"
rm -rf "$D" "$D.list"
JSAPP='export default function App() {\n  return <Button title="Delete" onPress={() => deleteAccount()} />;\n}\n'
fl_case "rs-19 a function stored by a ternary nothing calls is unsure" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  api.delete("/me")\n}\n' \
  App/H.swift 'let callback = enabled ? deleteAccount : nil\n'
fl_case "rs-20 a callee called only under #if DEBUG gives no proof" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n#if DEBUG\n  erase()\n#endif\n}\n' \
  App/E.swift 'func erase() {\n  api.delete("/users/me")\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-20b a callee called only from a function nothing calls gives no proof" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  print("soon")\n}\nfunc neverCalled() {\n  erase()\n}\n' \
  App/E.swift 'func erase() {\n  api.delete("/users/me")\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-21 a delete call quoted in a string is not a deletion" "UNSURE" \
  App/account.ts 'export function deleteAccount() {\n  const example = "Example: api.delete(\047/me\047)";\n}\n' \
  App/App.tsx "$JSAPP"
fl_case "rs-21b a user delete inside a template literal is not a deletion" "UNSURE" \
  App/account.ts 'export function deleteAccount() {\n  const example = `user.delete()`;\n}\n' \
  App/App.tsx "$JSAPP"
fl_case "rs-22 an admin delete whose first argument is another user is not proof" "UNSURE" \
  App/account.ts 'export async function deleteAccount() {\n  await supabase.auth.admin.deleteUser(otherId, currentUser != null);\n}\n' \
  App/App.tsx "$JSAPP"
fl_case "rs-22b a multi line admin delete of the signed in user is a real deletion" "CLEAN" \
  App/account.ts 'export async function deleteAccount() {\n  await supabase.auth.admin.deleteUser(\n    user.id\n  );\n}\n' \
  App/App.tsx "$JSAPP"
fl_case "rs-23 a DELETE request is not sent by a send of another request" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  var req = URLRequest(url: URL(string: "https://api.x.io/users/me")!)\n  req.httpMethod = "DELETE"\n  URLSession.shared.dataTask(with: pingURL).resume()\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-23b a DELETE request sent with bytes(for:) is a real deletion" "CLEAN" \
  App/S.swift 'func deleteAccount() async throws {\n  var req = URLRequest(url: URL(string: "https://api.x.io/users/me")!)\n  req.httpMethod = "DELETE"\n  _ = try await URLSession.shared.bytes(for: req)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-24 a built admin delete command nobody sends is not proof" "UNSURE" \
  App/account.ts 'export function deleteAccount() {\n  const command = new AdminDeleteUserCommand({ Username: userId });\n}\n' \
  App/App.tsx "$JSAPP"
fl_case "rs-25 a users id path with a friend id beside a mention of the user is not proof" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  let id = friend.id\n  api.delete("/users/" + id); print(userId)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-25b a users id path with a local set to the user id is a real deletion" "CLEAN" \
  App/S.swift 'func deleteAccount() {\n  let id = currentUserId\n  api.delete("/users/" + id)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-26 the user id forwarded into another argument is not the deleted id" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  eraseForAudit(userId)\n}\nfunc eraseForAudit(_ actorId: String) {\n  erase(id: otherId, actorId: actorId)\n}\nfunc erase(id: String, actorId: String) {\n  api.delete("/users/" + id)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-26c the deleted id is read at its own position, not the first" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  eraseForAudit(userId)\n}\nfunc eraseForAudit(_ actorId: String) {\n  erase(actorId: actorId, id: otherId)\n}\nfunc erase(actorId: String, id: String) {\n  api.delete("/users/" + id)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-26b the user id forwarded into the deleted id is a real deletion" "CLEAN" \
  App/S.swift 'func deleteAccount() {\n  eraseForAudit(userId)\n}\nfunc eraseForAudit(_ actorId: String) {\n  erase(id: actorId, actorId: actorId)\n}\nfunc erase(id: String, actorId: String) {\n  api.delete("/users/" + id)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-27 a Retrofit HTTP annotation with method DELETE is a real deletion" "CLEAN" \
  App/Account.kt 'suspend fun deleteAccount() {\n  api.removeMe()\n}\n' \
  App/Api.kt 'interface Api {\n  @HTTP(method = "DELETE", path = "users/me", hasBody = true)\n  suspend fun removeMe()\n}\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
fl_case "rs-28 a friend id beside the user id in a two argument delete is not proof" "UNSURE" \
  App/Account.kt 'suspend fun deleteAccount() {\n  api.deleteUser(friendId, auth.uid)\n}\n' \
  App/Api.kt 'interface Api {\n  @DELETE("users/{id}")\n  suspend fun deleteUser(@Path("id") id: String, @Header("X-Actor") actor: String)\n}\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
D="$(mktemp -d)"; mkdir -p "$D/App"
python3 -c '
import sys
d = sys.argv[1]
q = chr(34)
open(d + "/App/account.ts", "w").write("export function deleteAccount() { api.delete(" + q + "/users/me" + q + "); }\n")
open(d + "/App/App.tsx", "w").write("export default function App() {\n" + "if (__DEV__)\n" * 1000 + "deleteAccount();\nreturn null;\n}\n")
' "$D"
find "$D" -type f > "$D.list"
got="$(python3 -c "$(sed -n "/<<'DELPY'/,/^DELPY/p" "$HERE/app-store-compliance-guard.sh" | sed '1d;$d')" "$D.list" 2>&1 | head -1)"
[ "$got" = UNSURE ] && ok "rs-29 a thousand nested dev conditions give a verdict, not a crash" || bad "rs-29 a thousand nested dev conditions give a verdict, not a crash (got: $got)"
rm -rf "$D" "$D.list"
fl_case "rs-30 a user id set only under #if DEBUG is not the Release id" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n#if DEBUG\n  let id = userId\n#else\n  let id = friendId\n#endif\n  api.delete("/users/" + id)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-30b a user id later reassigned to a friend is not proof" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  var id = user.id\n  id = friendId\n  api.delete("/users/" + id)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-31 the user id in an unrelated path does not prove the deleted id" "UNSURE" \
  App/account.ts 'async function deleteAccount() {\n  const id = friend.id;\n  const actor = user.id;\n  const audit = "/audit/" + actor;\n  await axios.delete("/users/" + id);\n}\ndeleteAccount();\n'
fl_case "rs-32 an admin delete of a field of the current user is not proof" "UNSURE" \
  App/account.ts 'async function deleteAccount() {\n  await supabase.auth.admin.deleteUser(currentUser.managerId);\n}\ndeleteAccount();\n'
fl_case "rs-32b an admin delete of a value built from the user id is not proof" "UNSURE" \
  App/account.ts 'async function deleteAccount() {\n  await supabase.auth.admin.deleteUser(user.id + "_archived");\n}\ndeleteAccount();\n'
fl_case "rs-33 a DELETE Request built across lines is not sent by fetching another URL" "UNSURE" \
  App/account.ts 'async function deleteAccount() {\n  const req = new Request("https://api.x.io/users/me", {\n    method: "DELETE"\n  });\n  await fetch("https://api.x.io/health");\n}\ndeleteAccount();\n'
fl_case "rs-33b a one line DELETE Request is not sent by fetching another URL" "UNSURE" \
  App/account.ts 'async function deleteAccount() {\n  const req = new Request("https://api.x.io/users/me", { method: "DELETE" });\n  await fetch("https://api.x.io/health");\n}\ndeleteAccount();\n'
fl_case "rs-33c a DELETE Request that is fetched is a real deletion" "CLEAN" \
  App/account.ts 'async function deleteAccount() {\n  const req = new Request("https://api.x.io/users/me", { method: "DELETE" });\n  await fetch(req);\n}\ndeleteAccount();\n'
fl_case "rs-34 a function in grouping parentheses is not handed to a call" "UNSURE" \
  App/account.ts 'async function deleteAccount() {\n  await axios.delete("/users/me");\n}\nconst unused = (deleteAccount);\n'
fl_case "rs-35 a delete inside a multi line template literal is not a deletion" "UNSURE" \
  App/account.ts 'async function deleteAccount() {\n  const example = `\n    await axios.delete("/users/me");\n  `;\n}\ndeleteAccount();\n'
fl_case "rs-36 a request sent by a send call spread over lines is a real deletion" "CLEAN" \
  App/S.swift 'func deleteAccount() async throws {\n  var req = URLRequest(url: URL(string: "https://api.x.io/users/me")!)\n  req.httpMethod = "DELETE"\n  _ = try await URLSession.shared.data(for:\n    req\n  )\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-37 a Retrofit method with its parameters on later lines is followed" "CLEAN" \
  App/Account.kt 'suspend fun deleteAccount() {\n  api.remove(userId)\n}\n' \
  App/Api.kt 'interface Api {\n  @DELETE("users/{id}")\n  suspend fun remove(\n    @Path("id") id: String\n  )\n}\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
fl_case "rs-38 a local that only falls back to the user id is not proof" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  let id = friend.id ?? userId\n  api.delete("/users/" + id)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-39 an account url literal beside a device request is not the request" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  let accountURL = URL(string: "https://api.x.io/users/me")!\n  var req = URLRequest(url: URL(string: "https://api.x.io/devices/me")!)\n  req.httpMethod = "DELETE"\n  _ = try await URLSession.shared.data(for: req)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-40 a request sent before its method is set to DELETE is not a deletion" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  var req = URLRequest(url: URL(string: "https://api.x.io/users/me")!)\n  _ = try await URLSession.shared.data(for: req)\n  req.httpMethod = "DELETE"\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-40b a DELETE method overwritten before the send is not a deletion" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  var req = URLRequest(url: URL(string: "https://api.x.io/users/me")!)\n  req.httpMethod = "DELETE"\n  req.httpMethod = "GET"\n  _ = try await URLSession.shared.data(for: req)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-41 an app helper handed a DELETE method is not a proven send" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  try await send(URL(string: "https://api.x.io/users/me")!, method: "DELETE")\n}\n' \
  App/H.swift 'func send(_ url: URL, method: String) async throws {\n  _ = try await URLSession.shared.data(for: URLRequest(url: url))\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-42 a userId parameter called with another user is not proof" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  wipe(userId: "other-user")\n}\nfunc wipe(userId: String) {\n  api.delete("/users/\\(userId)")\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-42b a POST deleteAccount under another user is not proof" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  api.post("/users/other-user/deleteAccount")\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-42c a local named userId set to a friend is not the user id" "UNSURE" \
  App/Account.kt 'suspend fun deleteAccount() {\n  val userId = friend.id\n  api.deleteUser(userId)\n}\n' \
  App/Api.kt 'interface Api {\n  @DELETE("users/{id}")\n  suspend fun deleteUser(@Path("id") id: String)\n}\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
fl_case "rs-43 a function named like an entry type is not an entry point" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/me")\n}\n' \
  App/M.swift 'func MainActivity() {\n  deleteAccount()\n}\n'
fl_case "rs-44 a deletion inside if false never runs" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  if false {\n    api.delete("/users/me")\n  }\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-44b a deletion beside an unrelated if false still counts" "CLEAN" \
  App/S.swift 'func deleteAccount() {\n  if false {\n    print("x")\n  }\n  api.delete("/users/me")\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-45 a string built from the request is not its path" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  var request = URLRequest(url: URL(string: "https://api.x.io/devices/me")!)\n  let label = request.description + "/account"\n  request.httpMethod = "DELETE"\n  _ = try await URLSession.shared.data(for: request)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-46 a request replaced after its DELETE method is a fresh request" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  var request = URLRequest(url: URL(string: "https://api.x.io/account")!)\n  request.httpMethod = "DELETE"\n  request = URLRequest(url: URL(string: "https://api.x.io/devices/me")!)\n  _ = try await URLSession.shared.data(for: request)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-47 a delete path under another user is not proof" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  api.post("/users/friend/delete/account")\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-48 a deletion button only inside if false is no use" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/me")\n}\n' \
  App/V.swift 'struct V: View {\n  var body: some View {\n    if false {\n      Button("Delete account", action: deleteAccount)\n    }\n  }\n}\n' \
  App/R.swift '@main\nstruct DemoApp: App {\n  var body: some Scene { WindowGroup { V() } }\n}\n'
fl_case "rs-49 a deletion inside #if false is compiled out" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n#if false\n  api.delete("/users/me")\n#endif\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-49b a deletion in the #else of #if false is compiled in" "CLEAN" \
  App/S.swift 'func deleteAccount() {\n#if false\n  print("x")\n#else\n  api.delete("/users/me")\n#endif\n}\n' \
  "$BTN" "$BTNC"
HELPF=App/Help.swift; HELPC='let help = "mailto:help@example.com"\n'
fl_case "rs-50 a method change under a compound #if false or true still runs" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  var request = URLRequest(url: URL(string: "https://api.x.io/account")!)\n  request.httpMethod = "DELETE"\n#if false || true\n  request.httpMethod = "GET"\n#endif\n  _ = try await URLSession.shared.data(for: request)\n}\n' \
  "$BTN" "$BTNC" "$HELPF" "$HELPC"
fl_case "rs-51 an #if false near a multi line string is treated as dead, so it fires as on main" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  let text = """\n#if false\n"""\n  api.delete("/users/me")\n}\n' \
  "$BTN" "$BTNC" "$HELPF" "$HELPC"
fl_case "rs-52 a request whose url is reassigned gives no path proof" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  var request = URLRequest(url: URL(string: "https://api.x.io/")!)\n  request.url = URL(string: "https://api.x.io/account")!\n  request.httpMethod = "DELETE"\n  _ = try await URLSession.shared.data(for: request)\n}\n' \
  "$BTN" "$BTNC" "$HELPF" "$HELPC"
fl_case "rs-53 any assignment ending in the request name drops the method proof" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  var cache: (request: URLRequest?, flag: Bool) = (nil, false)\n  var request = URLRequest(url: URL(string: "https://api.x.io/account")!)\n  request.httpMethod = "DELETE"\n  cache.request = nil\n  _ = try await URLSession.shared.data(for: request)\n}\n' \
  "$BTN" "$BTNC" "$HELPF" "$HELPC"
fl_case "rs-54 a line holding an if false is dead, button included" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  try await api.delete("/users/me")\n}\n' \
  App/V.swift 'struct V: View {\n  var body: some View {\n    Button("Delete") { Task { try? await deleteAccount() } }; if false { Text("x") }\n  }\n}\n' \
  App/R.swift '@main\nstruct DemoApp: App {\n  var body: some Scene { WindowGroup { V() } }\n}\n' \
  "$HELPF" "$HELPC"
fl_case "rs-55 a deletion inside a same line if false is no proof" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  print("noop"); if false { api.delete("/users/me") }\n}\n' \
  "$BTN" "$BTNC" "$HELPF" "$HELPC"
fl_case "rs-56 replacing self.request after its DELETE method drops the method" "UNSURE" \
  App/S.swift 'struct V {\n  var request = URLRequest(url: URL(string: "https://api.x.io/")!)\n  mutating func deleteAccount() async throws {\n    request = URLRequest(url: URL(string: "https://api.x.io/account")!)\n    request.httpMethod = "DELETE"\n    self.request = URLRequest(url: URL(string: "https://api.x.io/account")!)\n    _ = try await URLSession.shared.data(for: request)\n  }\n}\n' \
  "$BTN" "$BTNC" "$HELPF" "$HELPC"
fl_case "rs-57 a request built through self gives no path proof and fires as on main" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  self.request = URLRequest(url: URL(string: "https://api.x.io/account")!)\n  request.httpMethod = "DELETE"\n  _ = try await URLSession.shared.data(for: request)\n}\n' \
  "$BTN" "$BTNC" "$HELPF" "$HELPC"
fl_case "rs-58 an overwritten request url gives no path proof" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  var request = URLRequest(url: URL(string: "https://api.x.io/")!)\n  request.url = URL(string: "https://api.x.io/account")!\n  request.url = URL(string: "https://api.x.io/devices/me")!\n  request.httpMethod = "DELETE"\n  _ = try await URLSession.shared.data(for: request)\n}\n' \
  "$BTN" "$BTNC" "$HELPF" "$HELPC"
fl_case "rs-59 a deletion under a compound #if false and true is dead" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n#if false && true\n  api.delete("/users/me")\n#endif\n}\n' \
  "$BTN" "$BTNC" "$HELPF" "$HELPC"
fl_case "rs-60 a raw string with triple quotes does not revive an #if false" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n  let marker = #"x"""#\n#if false\n  api.delete("/users/me")\n#endif\n}\n' \
  "$BTN" "$BTNC" "$HELPF" "$HELPC"
fl_case "rs-61 string text inside an #if false is no proof" "UNSURE" \
  App/S.swift 'func deleteAccount() {\n#if false\n  let text = """\napi.delete("/users/me")\n"""\n#endif\n}\n' \
  "$BTN" "$BTNC" "$HELPF" "$HELPC"
ZROOT='@main\nstruct DemoApp: App {\n  var body: some Scene {\n    WindowGroup { Settings() }\n  }\n}\n'
ZDEL='func deleteAccount() async throws {\n  var request = URLRequest(url: URL(string: "https://api.acme.io/account")!)\n  request.httpMethod = "DELETE"\n  _ = try await URLSession.shared.data(for: request)\n}\n'
fl_case "rs-62 a request url changed after the DELETE method drops the path proof" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  var request = URLRequest(url: URL(string: "https://api.acme.io/account")!)\n  request.httpMethod = "DELETE"\n  request.url = URL(string: "https://api.acme.io/devices/me")!\n  _ = try await URLSession.shared.data(for: request)\n}\n' \
  "$BTN" "$BTNC" "$HELPF" "$HELPC"
fl_case "rs-63 a deletion after an early return never runs" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  return\n  var request = URLRequest(url: URL(string: "https://api.acme.io/account")!)\n  request.httpMethod = "DELETE"\n  _ = try await URLSession.shared.data(for: request)\n}\n' \
  "$BTN" "$BTNC" "$HELPF" "$HELPC"
fl_case "rs-63b a deletion after a return inside a guard still runs" "CLEAN" \
  App/S.swift 'func deleteAccount() async throws {\n  guard ready else {\n    return\n  }\n  var request = URLRequest(url: URL(string: "https://api.acme.io/account")!)\n  request.httpMethod = "DELETE"\n  _ = try await URLSession.shared.data(for: request)\n}\n' \
  "$BTN" "$BTNC" "$HELPF" "$HELPC"
fl_case "rs-64 an indirect call reached only from an if false button is not reachable" "UNSURE" \
  App/S.swift "$ZDEL" App/R.swift "$ZROOT" \
  App/Settings.swift 'struct Settings: View {\n  var body: some View {\n    Text("Hello")\n    if false { Button("Delete") { doDelete() } }\n  }\n  func doDelete() {\n    Task { try? await deleteAccount() }\n  }\n}\n' \
  "$HELPF" "$HELPC"
fl_case "rs-65 a same named no-op method does not clear another type's deletion" "UNSURE" \
  App/S.swift 'struct Unused {\n  func deleteAccount() async throws {\n    var request = URLRequest(url: URL(string: "https://api.acme.io/account")!)\n    request.httpMethod = "DELETE"\n    _ = try await URLSession.shared.data(for: request)\n  }\n}\n' \
  App/Noop.swift 'enum Noop {\n  static func deleteAccount() {}\n}\n' \
  App/R.swift "$ZROOT" \
  App/Settings.swift 'struct Settings: View {\n  var body: some View {\n    Button("Delete") { Noop.deleteAccount() }\n  }\n}\n' \
  "$HELPF" "$HELPC"
# A # line inside a JS template literal is string text, never a directive (#2448). The trusted parser
# marks template text. Without it the follower reads the file as before, which the last control pins.
TPLDEL='async function deleteAccount() {\n  const req = new Request("https://api.x.io/users/me", { method: "DELETE" });\n  await fetch(req);\n}\ndeleteAccount();\n'
TPLLIVE='async function deleteAccount() { await axios.delete("/users/me"); }\ndeleteAccount();\n'
DELJS="$(cd / && node -e 'process.stdout.write(require.resolve(process.argv[1]))' "${BABEL_PARSER_DIR:-$(npm root -g 2>/dev/null)/@babel/parser}" 2>/dev/null)"
if [ -n "$DELJS" ]; then
export ASC_DEL_JS_PARSER="$DELJS"
fl_case "rs-66 an #if 0 line inside a template literal does not hide the deletion after it" "CLEAN" \
  App/account.ts "const HELP = \`\n#if 0\n\`;\n$TPLDEL"
fl_case "rs-66b an #if DEBUG line inside a template literal does not hide the deletion after it" "CLEAN" \
  App/account.ts "const HELP = \`\n#if DEBUG\n\`;\n$TPLDEL"
fl_case "rs-66c a deletion quoted in a template after an #if 0 line is still no proof" "UNSURE" \
  App/account.ts 'async function deleteAccount() {\n  const example = `\n#if 0\n    await axios.delete("/users/me");\n  `;\n}\ndeleteAccount();\n'
# A template inside a template expression nests, and its closing brace returns to the outer template.
fl_case "rs-66d an #if 0 in a nested template and an #endif in the outer one both stay string text" "CLEAN" \
  App/account.ts 'const HELP = `outer ${`\n#if 0\n`}\n#endif\n`;\n'"$TPLLIVE"
fl_case "rs-66e an #if 0 in the outer template and an #endif in a nested one both stay string text" "CLEAN" \
  App/account.ts 'const HELP = `outer\n#if 0\n${`\n#endif\n`}`;\n'"$TPLLIVE"
fl_case "rs-66f an #if 0 after a closed nested template stays in the outer template" "CLEAN" \
  App/account.ts 'const HELP = `a ${`b`} c\n#if 0\n`;\n'"$TPLLIVE"
fl_case "rs-66g an object literal brace in a template expression keeps the outer template" "CLEAN" \
  App/account.ts 'const HELP = `${ {k: 1}.k + `\n#if 0\n` }`;\n'"$TPLLIVE"
fl_case "rs-66h a deletion inside a nested template is string text, not proof" "UNSURE" \
  App/account.ts 'async function deleteAccount() {\n  const example = `outer ${`\n#if 0\n    await axios.delete("/users/me");\n`}`;\n}\ndeleteAccount();\n'
fl_case "rs-66i a regex holding a brace in a template expression keeps the template" "CLEAN" \
  App/account.ts 'const HELP = `${ /}/.test("") + `\n#if 0\n` }\n#endif\n`;\n'"$TPLLIVE"
fl_case "rs-66j a block comment holding a brace in a template expression keeps the template" "CLEAN" \
  App/account.ts 'const HELP = `${ /* } */ 1 + `\n#if 0\n` }\n#endif\n`;\n'"$TPLLIVE"
fl_case "rs-66k a line comment holding a template opener keeps the template" "CLEAN" \
  App/account.ts 'const HELP = `${ 1 // ${\n}\n#if 0\n`;\n'"$TPLLIVE"
fl_case "rs-66l a real #if 0 outside any template still hides the deletion" "UNSURE" \
  App/account.ts 'const HELP = `x`;\n#if 0\nasync function deleteAccount() { await axios.delete("/users/me"); }\n#endif\ndeleteAccount();\n'
fl_case "rs-66o a deletion after a closing backtick on the same line is read as code" "CLEAN" \
  App/account.ts 'async function deleteAccount() {\n  const t = `long\nexample`; await axios.delete("/users/me");\n}\ndeleteAccount();\n'
fl_case "rs-66p a call to the deletion after a closing backtick on the same line is a use" "CLEAN" \
  App/account.ts 'async function deleteAccount() { await axios.delete("/users/me"); }\nconst t = `a\nb`; deleteAccount();\n'
fl_case "rs-66q a path in a template argument of a real call is still read" "CLEAN" \
  App/account.ts 'const API = "https://api.x.io";\nexport async function deleteAccount() {\n  await fetch(`${API}/users/me`, { method: "DELETE" });\n}\ndeleteAccount();\n'
fl_case "rs-66r a caller written only in template text does not reach the deletion" "UNSURE" \
  App/account.ts 'async function deleteAccount() { await axios.delete("/users/me"); }\nfunction openSettings() { deleteAccount(); }\nconst doc = `\nopenSettings();\n`;\n'
unset ASC_DEL_JS_PARSER
dw_case "rs-66n the guard finds the parser itself and keeps a template #if 0 from hiding the deletion" quiet \
  App/account.ts "const HELP = \`\n#if 0\n\`;\n$TPLDEL" \
  App/c.ts 'export const C = "mailto:help@x.io";\n'
else
  echo "SKIP  rs-66 to rs-66l need node and @babel/parser"
fi
fl_case "rs-66m with no parser an #if 0 inside a template is read as before" "UNSURE" \
  App/account.ts "const HELP = \`\n#if 0\n\`;\n$TPLDEL"
# Send ordering. Each case failed a changed copy of the check that every other case passed (#2448).
fl_case "rs-67 a send earlier on the line that sets DELETE is not a deletion" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  var request = URLRequest(url: URL(string: "https://api.x.io/account")!)\n  _ = try await URLSession.shared.data(for: request); request.httpMethod = "DELETE"\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-67b a request replaced after its send on the same line was still sent with DELETE" "CLEAN" \
  App/S.swift 'func deleteAccount() async throws {\n  var request = URLRequest(url: URL(string: "https://api.x.io/account")!)\n  request.httpMethod = "DELETE"\n  _ = try await URLSession.shared.data(for: request); request = URLRequest(url: URL(string: "https://api.x.io/health")!)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-67c a method changed after the first send keeps the first send a deletion" "CLEAN" \
  App/S.swift 'func deleteAccount() async throws {\n  var request = URLRequest(url: URL(string: "https://api.x.io/account")!)\n  request.httpMethod = "DELETE"\n  _ = try await URLSession.shared.data(for: request)\n  request.httpMethod = "GET"\n  _ = try await URLSession.shared.data(for: request)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-67d a request named only five lines after a send of another request is not sent" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  var request = URLRequest(url: URL(string: "https://api.x.io/account")!)\n  request.httpMethod = "DELETE"\n  _ = try await URLSession.shared.data(for: URLRequest(url: URL(string: "https://api.x.io/health")!))\n  let a = 1\n  let b = 2\n  let c = 3\n  print(request)\n}\n' \
  "$BTN" "$BTNC"
fl_case "rs-67e a self.request assignment beside the local request drops the path proof" "UNSURE" \
  App/S.swift 'func deleteAccount() async throws {\n  var request = URLRequest(url: URL(string: "https://api.x.io/account")!)\n  self.request = URLRequest(url: URL(string: "https://api.x.io/devices/me")!)\n  request.httpMethod = "DELETE"\n  _ = try await URLSession.shared.data(for: request)\n}\n' \
  "$BTN" "$BTNC"
# Reassignment of the id handed on. Each case failed a changed copy of the check that every other case passed.
RAWIPE='func wipe(uid: String) {\n  api.delete("/users/\\(uid)")\n}\n'
fl_case "rs-67f a user.id set from the signed in auth user stays the user id" "CLEAN" \
  App/S.swift "func deleteAccount() {\n  user.id = Auth.auth().currentUser!.uid\n  wipe(uid: user.id)\n}\n$RAWIPE" \
  "$BTN" "$BTNC"
fl_case "rs-67g a uid set to the user id twice, once under DEBUG, stays the user id" "CLEAN" \
  App/S.swift "func deleteAccount() {\n  var uid = userId\n#if DEBUG\n  uid = userId\n#endif\n  wipe(uid: uid)\n}\n$RAWIPE" \
  "$BTN" "$BTNC"
fl_case "rs-67h a uid set to a friend on the line of the call is not the user id" "UNSURE" \
  App/S.swift "func deleteAccount() {\n  let uid = friend.id; wipe(uid: uid)\n}\n$RAWIPE" \
  "$BTN" "$BTNC"
fl_case "rs-67i a uid set to a friend on the function line is not the user id" "UNSURE" \
  App/S.swift "func deleteAccount() { let uid = friend.id\n  wipe(uid: uid)\n}\n$RAWIPE" \
  "$BTN" "$BTNC"
fl_case "rs-67j a property set to the user id only under DEBUG is not the Release id" "UNSURE" \
  App/S.swift "class VM {\n  var target = friend.id\n  func deleteAccount() {\n#if DEBUG\n    target = userId\n#endif\n    wipe(uid: target)\n  }\n  func wipe(uid: String) {\n    api.delete(\"/users/\\\\(uid)\")\n  }\n}\n" \
  "$BTN" "$BTNC"
# Known gaps, pinned so a change to them is seen (#2448). Both are read as main reads them.
fl_case "rs-68 a uid argument from outside the function is trusted, a known gap" "CLEAN" \
  App/S.swift 'func deleteAccount(uid: String) {\n  api.delete("/users/\\(uid)")\n}\n' \
  App/DeleteButton.swift 'let deleteButton = Button("Delete") { deleteAccount(uid: uid) }\n'
fl_case "rs-68b a deletion inside while false is not read as dead, a known gap" "CLEAN" \
  App/S.swift 'func deleteAccount() {\n  while false {\n    api.delete("/users/me")\n  }\n}\n' \
  "$BTN" "$BTNC"
dw_case "rs-12 a sensor deactivate endpoint does not cancel a real deletion" quiet \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/me")\n}\n' \
  App/Sensor.swift 'func stop() { api.post("/sensors/deactivate") }\n' \
  "$BTN" "$BTNC"
dw_case "rs-12b a bare deactivate endpoint still counts" fire \
  App/S.swift 'func deleteAccount() {\n  api.delete("/users/me")\n}\n' \
  App/Close.swift 'func close() { api.post("/deactivate") }\n' \
  "$BTN" "$BTNC"
# A use site file, and the file defining the deletion, are read in full. A weak path anywhere in them is followed.
fl_case "wf-1 a Swift switch default next to the deletion case is weak" "WEAK App/Mail.swift 2" \
  App/V.swift 'func onPick(i: Int) {\n  switch i {\n  case 0: Task { try? await Acct.deleteAccount() }\n  default: openMail()\n  }\n}\n' \
  App/Acct.swift 'enum Acct {\n  static func deleteAccount() async throws {\n    try await api.delete("/users/me")\n  }\n}\n' \
  App/Mail.swift 'func openMail() {\n  UIApplication.shared.open(URL(string: "mailto:help@x.io")!)\n}\n'
fl_case "wf-2 a braceless Kotlin when else arm is weak" "WEAK App/Mail.kt 2" \
  App/V.kt 'fun onPick(region: Region) {\n  when (region) {\n    Region.EU -> viewModelScope.launch { api.deleteAccount() }\n    else -> openMail(ctx)\n  }\n}\n' \
  App/Api.kt 'interface Api {\n  @DELETE("users/me")\n  suspend fun deleteAccount()\n}\n' \
  App/Mail.kt 'fun openMail(ctx: Context) {\n  ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("mailto:help@x.io")))\n}\n'
fl_case "wf-3 a Dart switch default next to the deletion case is weak" "WEAK App/mail.dart 2" \
  App/v.dart 'void onPick(Region region) {\n  switch (region) {\n    case Region.eu: deleteAccount(); break;\n    default: openMail();\n  }\n}\n' \
  App/acct.dart 'Future<void> deleteAccount() async {\n  await api.delete("/users/me");\n}\n' \
  App/mail.dart 'void openMail() {\n  launchUrl(Uri.parse("mailto:help@x.io"));\n}\n'
fl_case "wf-4 a multi line ternary whose other side opens a mailto is weak" "WEAK App/mail.ts 2" \
  App/V.tsx 'export const V = () => (\n  <Button\n    onPress={isPremium\n      ? deleteAccount\n      : openMail}\n  />\n);\n' \
  App/acct.ts 'export async function deleteAccount() {\n  await api.delete("/users/me");\n}\n' \
  App/mail.ts 'export function openMail() {\n  Linking.openURL("mailto:help@x.io");\n}\n'
fl_case "wf-5 a JS guard clause that opens a mailto and returns is weak" "WEAK App/mail.ts 2" \
  App/V.ts 'export function onDelete() {\n  if (!canDelete) { openMail(); return; }\n  deleteAccount();\n}\n' \
  App/acct.ts 'export async function deleteAccount() {\n  await api.delete("/users/me");\n}\n' \
  App/mail.ts 'export function openMail() {\n  Linking.openURL("mailto:help@x.io");\n}\n'
fl_case "wf-6 a Swift guard else that opens a mailto is weak" "WEAK App/Mail.swift 2" \
  App/V.swift 'func onDelete() {\n  guard canDelete else { openMail(); return }\n  deleteAccount()\n}\n' \
  App/Acct.swift 'func deleteAccount() {\n  api.delete("/users/me")\n}\n' \
  App/Mail.swift 'func openMail() {\n  UIApplication.shared.open(URL(string: "mailto:help@x.io")!)\n}\n'
fl_case "wf-7 a failure fallback after a real deletion that opens a mailto is weak" "WEAK App/Mail.kt 2" \
  App/Acct.kt 'suspend fun deleteAccount() = runCatching {\n  api.delete("/users/me")\n}.onFailure {\n  openMail(ctx)\n}\n' \
  App/Mail.kt 'fun openMail(ctx: Context) {\n  ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("mailto:help@x.io")))\n}\n' \
  App/DeleteButton.kt 'val deleteButton = Button(onClick = { deleteAccount() })\n'
fl_case "wf-8 a Swift catch after a real deletion that opens a mailto is weak" "WEAK App/Mail.swift 2" \
  App/Acct.swift 'func deleteAccount() async {\n  do {\n    try await api.delete("/users/me")\n  } catch {\n    openMail()\n  }\n}\n' \
  App/Mail.swift 'func openMail() {\n  UIApplication.shared.open(URL(string: "mailto:help@x.io")!)\n}\n' \
  App/DeleteButton.swift 'struct DeleteButton: View {\n  var body: some View { Button("Delete") { Task { await deleteAccount() } } }\n}\n'
dw_case "wf-1 a Swift switch default next to the deletion case is flagged" fire \
  App/V.swift 'func onPick(i: Int) {\n  switch i {\n  case 0: Task { try? await Acct.deleteAccount() }\n  default: openMail()\n  }\n}\n' \
  App/Acct.swift 'enum Acct {\n  static func deleteAccount() async throws {\n    try await api.delete("/users/me")\n  }\n}\n' \
  App/Mail.swift 'func openMail() {\n  UIApplication.shared.open(URL(string: "mailto:help@x.io")!)\n}\n'
fl_case "wf-9 a used deletion in a settings screen with nothing weak reachable is clean" "CLEAN" \
  App/Settings.swift 'struct Settings: View {\n  var body: some View {\n    Button("Delete account") { Task { try? await deleteAccount() } }\n  }\n}\n' \
  App/Acct.swift 'func deleteAccount() async throws {\n  try await api.delete("/users/me")\n}\n' \
  App/Root.swift '@main\nstruct DemoApp: App {\n  var body: some Scene { WindowGroup { Settings() } }\n}\n'
# A use counts only when a Release build can reach it. Debug, simulator and preview code, and a type
# nothing reaches from an app entry point, never make the deletion clean.
RR_ACC='enum AccountService {\n  static func deleteAccount() async throws {\n    var req = URLRequest(url: URL(string: "https://api.example.com/v1/users/me")!)\n    req.httpMethod = "DELETE"\n    _ = try await URLSession.shared.data(for: req)\n  }\n}\n'
RR_SET='struct SettingsView: View {\n  var body: some View {\n    List {\n      Link("Email us to close your profile", destination: Support.mailURL)\n    }\n  }\n}\n'
RR_SUP='enum Support { static let mailURL = URL(string: "mailto:help@example.com")! }\n'
RR_BTN='    Button("Delete my data") { Task { try? await AccountService.deleteAccount() } }\n'
RR_DBG="struct DebugMenu: View {\n  var body: some View {\n    #if DEBUG\n$RR_BTN    #endif\n  }\n}\n"
RR_DEL="struct DeleteAccountView: View {\n  @State private var busy = false\n  var body: some View {\n$RR_BTN  }\n}\n"
RR_ROOT='@main\nstruct DemoApp: App {\n  var body: some Scene { WindowGroup { RootView() } }\n}\n'
RR_TS_ACC='export async function deleteAccount() {\n  await api.delete("/users/me");\n}\n'
RR_TS_SUP='export const MAIL = "mailto:help@x.io";\n'
for k in fl dw; do
  if [ "$k" = fl ]; then want=UNSURE; else want=fire; fi
  ${k}_case "rr-1 a deletion called only from a DEBUG block of an unused view is not clean" "$want" \
    App/SettingsView.swift "$RR_SET" App/AccountService.swift "$RR_ACC" App/DebugMenu.swift "$RR_DBG" App/Support.swift "$RR_SUP"
  ${k}_case "rr-2 a deletion called only from a view nothing presents is not clean" "$want" \
    App/SettingsView.swift "$RR_SET" App/AccountService.swift "$RR_ACC" App/DeleteAccountView.swift "$RR_DEL" App/Support.swift "$RR_SUP"
  ${k}_case "rr-3 a deletion inside a DEBUG block of a presented view is not clean" "$want" \
    App/Root.swift '@main\nstruct DemoApp: App {\n  var body: some Scene { WindowGroup { DebugMenu() } }\n}\n' \
    App/SettingsView.swift "$RR_SET" App/AccountService.swift "$RR_ACC" App/DebugMenu.swift "$RR_DBG" App/Support.swift "$RR_SUP"
  ${k}_case "rr-5 a deletion called only from a preview is not clean" "$want" \
    App/SettingsView.swift "$RR_SET" App/AccountService.swift "$RR_ACC" App/Support.swift "$RR_SUP" \
    App/Preview.swift "#Preview {\n$RR_BTN}\n"
  ${k}_case "rr-6 a deletion called only from a PreviewProvider is not clean" "$want" \
    App/Root.swift '@main\nstruct DemoApp: App {\n  var body: some Scene { WindowGroup { DeleteAccountView_Previews.previews } }\n}\n' \
    App/SettingsView.swift "$RR_SET" App/AccountService.swift "$RR_ACC" App/Support.swift "$RR_SUP" \
    App/Preview.swift "struct DeleteAccountView_Previews: PreviewProvider {\n  static var previews: some View {\n$RR_BTN  }\n}\n"
  ${k}_case "rr-7 a deletion inside a JS __DEV__ block is not clean" "$want" \
    App/index.js 'AppRegistry.registerComponent("x", () => App);\n' \
    App/App.tsx 'export default function App() {\n  if (__DEV__) {\n    return <Button onPress={() => deleteAccount()} />;\n  }\n  return <Home />;\n}\n' \
    App/account.ts "$RR_TS_ACC" App/support.ts "$RR_TS_SUP"
  ${k}_case "rr-8 a deletion called only from a React component nothing renders is not clean" "$want" \
    App/App.tsx 'export default function App() {\n  return <Home />;\n}\n' \
    App/DeleteScreen.tsx 'export function DeleteScreen() {\n  return <Button onPress={() => deleteAccount()} />;\n}\n' \
    App/account.ts "$RR_TS_ACC" App/support.ts "$RR_TS_SUP"
  ${k}_case "rr-9 a deletion called only from a Flutter widget nothing builds is not clean" "$want" \
    App/main.dart 'void main() => runApp(HomeApp());\nclass HomeApp extends StatelessWidget {\n  Widget build(BuildContext c) {\n    return Text("Home");\n  }\n}\n' \
    App/delete.dart 'class DeleteScreen extends StatelessWidget {\n  Widget build(BuildContext c) {\n    return TextButton(onPressed: () => deleteAccount(), child: Text("Delete"));\n  }\n}\n' \
    App/acct.dart 'Future<void> deleteAccount() async {\n  await api.delete("/users/me");\n}\n' \
    App/mail.dart 'const mail = "mailto:help@x.io";\n'
done
RR_HELP='struct HelpView: View {\n  var body: some View { Link("Email us", destination: Support.mailURL) }\n}\n'
for k in fl dw; do
  if [ "$k" = fl ]; then want=CLEAN; else want=quiet; fi
  ${k}_case "rp-1 a deletion called from a settings view the root view presents is clean" "$want" \
    App/Root.swift "$RR_ROOT" App/AccountService.swift "$RR_ACC" App/Support.swift "$RR_SUP" App/HelpView.swift "$RR_HELP" \
    App/RootView.swift 'struct RootView: View {\n  var body: some View { TabView { SettingsView(); HelpView() } }\n}\n' \
    App/SettingsView.swift "struct SettingsView: View {\n  var body: some View {\n$RR_BTN  }\n}\n"
  ${k}_case "rp-2 a deletion called from a NavigationLink destination view is clean" "$want" \
    App/Root.swift "$RR_ROOT" App/AccountService.swift "$RR_ACC" App/Support.swift "$RR_SUP" App/HelpView.swift "$RR_HELP" \
    App/RootView.swift 'struct RootView: View {\n  var body: some View { NavigationStack { SettingsView(); HelpView() } }\n}\n' \
    App/SettingsView.swift 'struct SettingsView: View {\n  var body: some View {\n    NavigationLink("Delete account", destination: DeleteAccountView())\n  }\n}\n' \
    App/DeleteAccountView.swift "$RR_DEL"
  ${k}_case "rp-3 a deletion in the release branch of a DEBUG check is clean" "$want" \
    App/Root.swift '@main\nstruct DemoApp: App {\n  var body: some Scene { WindowGroup { DebugMenu(); HelpView() } }\n}\n' \
    App/AccountService.swift "$RR_ACC" App/Support.swift "$RR_SUP" App/HelpView.swift "$RR_HELP" \
    App/DebugMenu.swift "struct DebugMenu: View {\n  var body: some View {\n    #if DEBUG\n    Text(\"debug\")\n    #else\n$RR_BTN    #endif\n  }\n}\n"
  ${k}_case "rp-4 a deletion called from a React component the app renders is clean" "$want" \
    App/App.tsx 'export default function App() {\n  return <DeleteScreen />;\n}\n' \
    App/DeleteScreen.tsx 'export function DeleteScreen() {\n  return <Button onPress={() => deleteAccount()} />;\n}\n' \
    App/account.ts "$RR_TS_ACC" App/support.ts "$RR_TS_SUP"
done

# Round 8. Every named function is a unit that needs a chain back to an entry point, like a type.
# Any debug condition, in any combination, and any statement naming a dev flag never counts.
RR_KT_API='interface Api {\n  @DELETE("users/me")\n  suspend fun deleteUser(@Path("id") id: String)\n}\n'
RR_KT_ACC='object AccountService {\n  suspend fun deleteAccount() {\n    api.deleteUser("me")\n  }\n}\n'
RR_KT_DEL='@Composable\nfun DeleteScreen() {\n  Button(onClick = { AccountService.deleteAccount() }) { Text("x") }\n}\n'
for k in fl dw; do
  if [ "$k" = fl ]; then want=UNSURE; else want=fire; fi
  ${k}_case "rr-10 a deletion called only from a Swift function nothing calls is not clean" "$want" \
    App/R.swift "$RR_ROOT" App/H.swift "$RR_HELP" App/Support.swift "$RR_SUP" App/A.swift "$RR_ACC" \
    App/Root.swift 'struct RootView: View {\n  var body: some View {\n    HelpView()\n  }\n}\n' \
    App/D.swift 'func legacyWipe() {\n  Task { try? await AccountService.deleteAccount() }\n}\n'
  ${k}_case "rr-11 a deletion called only from a Compose screen nothing shows is not clean" "$want" \
    App/Api.kt "$RR_KT_API" App/Acc.kt "$RR_KT_ACC" App/Mail.kt 'val SUPPORT_MAIL = "mailto:help@x.io"\n' \
    App/Main.kt 'class MainActivity : ComponentActivity() {\n  override fun onCreate(b: Bundle?) {\n    setContent { Home() }\n  }\n}\n' \
    App/Home.kt '@Composable\nfun Home() {\n  Text("hi")\n}\n' App/Del.kt "$RR_KT_DEL"
  ${k}_case "rr-12 a deletion called only from an exported function nothing imports is not clean" "$want" \
    App/account.ts "$RR_TS_ACC" App/support.ts "$RR_TS_SUP" \
    App/App.tsx 'export default function App() {\n  return <Home />;\n}\n' \
    App/wipe.ts 'import { deleteAccount } from "./account";\nexport function legacyWipe() {\n  deleteAccount();\n}\n'
  ${k}_case "rr-13 a deletion under a compound DEBUG condition is not clean" "$want" \
    App/R.swift "$RR_ROOT" App/H.swift "$RR_HELP" App/Support.swift "$RR_SUP" App/A.swift "$RR_ACC" \
    App/Root.swift 'struct RootView: View {\n  var body: some View {\n    HelpView()\n    #if DEBUG && !targetEnvironment(simulator)\n    EraseSheet()\n    #endif\n  }\n}\n' \
    App/D.swift "struct EraseSheet: View {\n  var body: some View {\n$RR_BTN  }\n}\n"
  ${k}_case "rr-14 a deletion in a JS __DEV__ ternary is not clean" "$want" \
    App/account.ts "$RR_TS_ACC" App/support.ts "$RR_TS_SUP" \
    App/App.tsx 'export default function App() {\n  return (\n    <View>\n      {__DEV__ ? <Button onPress={() => deleteAccount()} /> : null}\n    </View>\n  );\n}\n'
  ${k}_case "rr-15 a deletion behind a braceless JS __DEV__ if is not clean" "$want" \
    App/account.ts "$RR_TS_ACC" App/support.ts "$RR_TS_SUP" \
    App/App.tsx 'export default function App() {\n  if (__DEV__)\n    return <Button onPress={() => deleteAccount()} />;\n  return <Home />;\n}\n'
  ${k}_case "rr-16 a deletion in the else of a compound DEBUG condition is not clean" "$want" \
    App/R.swift '@main\nstruct DemoApp: App {\n  var body: some Scene { WindowGroup { DebugMenu(); HelpView() } }\n}\n' \
    App/H.swift "$RR_HELP" App/Support.swift "$RR_SUP" App/A.swift "$RR_ACC" \
    App/DebugMenu.swift "struct DebugMenu: View {\n  var body: some View {\n    #if DEBUG || BETA\n    Text(\"debug\")\n    #else\n$RR_BTN    #endif\n  }\n}\n"
  ${k}_case "rr-17 a deletion in an unused method of a presented view is not clean" "$want" \
    App/R.swift "$RR_ROOT" App/H.swift "$RR_HELP" App/Support.swift "$RR_SUP" App/A.swift "$RR_ACC" \
    App/Root.swift 'struct RootView: View {\n  var body: some View {\n    HelpView()\n  }\n  func legacyWipe() {\n    Task { try? await AccountService.deleteAccount() }\n  }\n}\n'
done
for k in fl dw; do
  if [ "$k" = fl ]; then want=CLEAN; else want=quiet; fi
  ${k}_case "rp-5 a deletion in the body of the @main App is clean" "$want" \
    App/A.swift "$RR_ACC" App/Support.swift "$RR_SUP" App/H.swift "$RR_HELP" \
    App/R.swift "@main\nstruct DemoApp: App {\n  var body: some Scene {\n    WindowGroup {\n$RR_BTN    }\n  }\n}\n"
  ${k}_case "rp-6 a Compose screen MainActivity sets as content is clean" "$want" \
    App/Api.kt "$RR_KT_API" App/Acc.kt "$RR_KT_ACC" App/Mail.kt 'val SUPPORT_MAIL = "mailto:help@x.io"\n' \
    App/Main.kt 'class MainActivity : ComponentActivity() {\n  override fun onCreate(b: Bundle?) {\n    setContent { DeleteScreen() }\n  }\n}\n' \
    App/Del.kt "$RR_KT_DEL"
  ${k}_case "rp-7 a Swift function the root view calls is clean" "$want" \
    App/R.swift "$RR_ROOT" App/H.swift "$RR_HELP" App/Support.swift "$RR_SUP" App/A.swift "$RR_ACC" \
    App/Root.swift 'struct RootView: View {\n  var body: some View {\n    HelpView()\n    Button("Delete") { legacyWipe() }\n  }\n}\n' \
    App/D.swift 'func legacyWipe() {\n  Task { try? await AccountService.deleteAccount() }\n}\n'
done
# A dense dead cluster of views is searched once, quickly, and gives no clearance.
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '%b' "$RR_ACC" > "$D/App/A.swift"; printf '%b' "$RR_SUP" > "$D/App/Support.swift"
python3 -c '
import sys
d = sys.argv[1]
for i in range(20):
    refs = "".join("    T%d()\n" % ((i + k) % 20) for k in range(1, 8))
    use = "    Button(" + chr(34) + "x" + chr(34) + ") { Task { try? await AccountService.deleteAccount() } }\n" if i == 0 else ""
    open("%s/App/T%d.swift" % (d, i), "w").write("struct T%d: View {\n  var body: some View {\n%s%s  }\n}\n" % (i, refs, use))
' "$D"
find "$D" -type f > "$D.list"
t0="$(now)"
got="$(python3 -c "$(sed -n "/<<'DELPY'/,/^DELPY/p" "$HERE/app-store-compliance-guard.sh" | sed '1d;$d')" "$D.list" 2>&1 | head -1)"
t1="$(now)"
[ "$got" = UNSURE ] && python3 -c "import sys; sys.exit(0 if ($t1 - $t0) < 3 else 1)" && ok "rr-18 a 20 view dead cluster of degree 7 is unsure in under 3 seconds" || bad "rr-18 a 20 view dead cluster of degree 7 is unsure in under 3 seconds (got: $got)"
rm -rf "$D" "$D.list"

# Round 9. CLEAN needs positive proof. A weak token anywhere in a file the deletion reaches is weak,
# and a call that may land in code the follower does not parse is unsure.
R9_ROOT='struct RootView: View {\n  var body: some View {\n    Button("Delete my data") { Task { try? await AccountService.deleteAccount() } }\n'
R9_TS_APP='import { deleteAccount } from "./account";\nimport support from "./support";\nexport default function App() {\n  return <View><Button onPress={() => deleteAccount()} /><Button onPress={support.open} /></View>;\n}\n'
R9_OBJC='@implementation MailHelper\n+ (void)openSupport {\n  [[UIApplication sharedApplication] openURL:[NSURL URLWithString:@"mailto:h@x.io"]];\n}\n@end\n'
fl_case "r9-1 a one line type holding a one line mailto member is weak" "WEAK App/Help.swift 1" \
  App/R.swift "$RR_ROOT" App/A.swift "$RR_ACC" \
  App/Help.swift 'enum Support { static var supportMailURL: URL { URL(string: "mailto:h@x.io")! } }\n' \
  App/Root.swift "$R9_ROOT"'    Link("x", destination: Support.supportMailURL)\n  }\n}\n'
dw_case "r9-1 a one line type holding a one line mailto member is flagged" fire \
  App/R.swift "$RR_ROOT" App/A.swift "$RR_ACC" \
  App/Help.swift 'enum Support { static var supportMailURL: URL { URL(string: "mailto:h@x.io")! } }\n' \
  App/Root.swift "$R9_ROOT"'    Link("x", destination: Support.supportMailURL)\n  }\n}\n'
fl_case "r9-2 a one line Swift extension method that opens a mailto is weak" "WEAK App/Ext.swift 1" \
  App/R.swift "$RR_ROOT" App/A.swift "$RR_ACC" \
  App/Ext.swift 'extension String { func composeSupportMessage() { UIApplication.shared.open(URL(string: "mailto:a@b.c")!) } }\n' \
  App/Root.swift "$R9_ROOT"'    Button("x") { "a".composeSupportMessage() }\n  }\n}\n'
dw_case "r9-2 a one line Swift extension method that opens a mailto is flagged" fire \
  App/R.swift "$RR_ROOT" App/A.swift "$RR_ACC" \
  App/Ext.swift 'extension String { func composeSupportMessage() { UIApplication.shared.open(URL(string: "mailto:a@b.c")!) } }\n' \
  App/Root.swift "$R9_ROOT"'    Button("x") { "a".composeSupportMessage() }\n  }\n}\n'
fl_case "r9-3 a one line default export object whose method opens a mailto is weak" "WEAK App/support.ts 1" \
  App/account.ts "$RR_TS_ACC" App/App.tsx "$R9_TS_APP" \
  App/support.ts 'export default { open() { Linking.openURL("mailto:h@x.io"); } };\n'
dw_case "r9-3 a one line default export object whose method opens a mailto is flagged" fire \
  App/account.ts "$RR_TS_ACC" App/App.tsx "$R9_TS_APP" \
  App/support.ts 'export default { open() { Linking.openURL("mailto:h@x.io"); } };\n'
fl_case "r9-4 a call into an Objective-C file the follower does not parse is unsure" "UNSURE" \
  App/R.swift "$RR_ROOT" App/A.swift "$RR_ACC" App/MailHelper.m "$R9_OBJC" \
  App/Root.swift "$R9_ROOT"'    Button("h") { MailHelper.openSupport() }\n  }\n}\n'
dw_case "r9-4 a mailto in an Objective-C file the deletion screen calls is flagged" fire \
  App/R.swift "$RR_ROOT" App/A.swift "$RR_ACC" App/MailHelper.m "$R9_OBJC" \
  App/Root.swift "$R9_ROOT"'    Button("h") { MailHelper.openSupport() }\n  }\n}\n'
R9_U2_SET='import React from "react";\nimport { View, Button, Alert } from "react-native";\nimport { deleteAccount } from "./api/account";\nexport default function Settings() {\n  const onDelete = async () => {\n    await deleteAccount();\n    Alert.alert("Deleted");\n  };\n  return <View><Button title="Delete account" onPress={onDelete} /></View>;\n}\n'
R9_U2_APP='import React from "react";\nimport { NavigationContainer } from "@react-navigation/native";\nimport { createNativeStackNavigator } from "@react-navigation/native-stack";\nimport Settings from "./Settings";\nconst Stack = createNativeStackNavigator();\nexport default function App() {\n  return (\n    <NavigationContainer>\n      <Stack.Navigator><Stack.Screen name="Settings" component={Settings} /></Stack.Navigator>\n    </NavigationContainer>\n  );\n}\n'
for k in fl dw; do
  if [ "$k" = fl ]; then want=CLEAN; else want=quiet; fi
  ${k}_case "r9-5 a Swift deletion with nothing weak reachable is clean" "$want" \
    App/R.swift "$RR_ROOT" App/A.swift "$RR_ACC" App/Root.swift "$R9_ROOT"'  }\n}\n'
  ${k}_case "r9-6 a React Native deletion is clean beside a mailto in a file nothing imports" "$want" \
    App/Settings.tsx "$R9_U2_SET" App/App.tsx "$R9_U2_APP" \
    App/old.ts 'import { Linking } from "react-native";\nexport const contact = () => Linking.openURL("mailto:support@x.io");\n' \
    App/api/account.ts 'import { api } from "./client";\nexport async function deleteAccount() {\n  return api.delete("/users/me");\n}\n' \
    App/api/client.ts 'import axios from "axios";\nexport const api = axios.create({ baseURL: "https://api.x.io/v1" });\n'
done

# 52 A cross-platform app selling digital goods through a store plugin, and physical goods through a
# payment SDK, is not an external-payment violation. Without the plugin it still is.
mk_flutter_pay() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/Runner" "$d/android/app/src/main" "$d/lib"
  printf 'name: t\ndependencies:\n  razorpay_flutter: ^1.3.0\n%b' "$1" > "$d/pubspec.yaml"
  printf '<plist><dict></dict></plist>' > "$d/ios/Runner/Info.plist"
  printf '{}' > "$d/ios/Runner/PrivacyInfo.xcprivacy"
  printf '<manifest package="t"/>' > "$d/android/app/src/main/AndroidManifest.xml"
  echo "$d"
}
D="$(mk_flutter_pay '  in_app_purchase: ^3.2.0\n')"; OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +(GOOGLE-PLAY-BILLING|APPLE-3\.1\.1-EXTERNAL-PAYMENT) ' <<<"$OUT" && bad "Store purchase plugin satisfies both IAP checks" || ok "Store purchase plugin satisfies both IAP checks"
rm -rf "$D"
D="$(mk_flutter_pay '')"; OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-PLAY-BILLING' <<<"$OUT" && grep -q 'APPLE-3.1.1-EXTERNAL-PAYMENT' <<<"$OUT" && ok "Payment SDK with no store plugin still fires both IAP checks" || bad "Payment SDK with no store plugin still fires both IAP checks"
rm -rf "$D"
# @braintree/sanitize-url, which mermaid pulls in, is a URL helper, not the Braintree payment SDK.
mk_braintree() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/android/app/src/main"
  printf '<manifest package="t"/>' > "$d/android/app/src/main/AndroidManifest.xml"
  printf 'dependencies { %s }\n' "$1" > "$d/android/app/build.gradle"
  printf '{"dependencies":{"react-native":"0.76.0","mermaid":"^11.4.0"}}' > "$d/package.json"
  printf '{"packages":{"node_modules/@braintree/sanitize-url":{"version":"7.1.1"}}}' > "$d/package-lock.json"
  echo "$d"
}
D="$(mk_braintree '')"; OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-PLAY-BILLING ' <<<"$OUT" && bad "@braintree/sanitize-url is not a payment SDK" || ok "@braintree/sanitize-url is not a payment SDK"
rm -rf "$D"
D="$(mk_braintree 'implementation "com.braintreepayments.api:drop-in:6.16.0"')"; rm -f "$D/package-lock.json"; OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-PLAY-BILLING ' <<<"$OUT" && ok "Braintree Android SDK still fires Play Billing" || bad "Braintree Android SDK still fires Play Billing"
rm -rf "$D"
# Plugins that wrap Braintree under other names still fire, as on main.
for dep in '"cordova-plugin-braintree":"1.0.0"' '"@capgo/capacitor-braintree":"7.0.0"' '"braintree-web-drop-in":"1.43.0"'; do
  D="$(mk_braintree '')"; rm -f "$D/package-lock.json"; printf '{"dependencies":{"react-native":"0.76.0",%s}}' "$dep" > "$D/package.json"; OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'GOOGLE-PLAY-BILLING ' <<<"$OUT" && ok "Braintree plugin $dep still fires Play Billing" || bad "Braintree plugin $dep still fires Play Billing"
  rm -rf "$D"
done
D="$(mk_braintree '')"; rm -f "$D/package-lock.json"; printf 'dependencies:\n  braintree_flutter_plus: ^4.0.0\n' > "$D/pubspec.yaml"; OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-PLAY-BILLING ' <<<"$OUT" && ok "Flutter braintree_flutter_plus still fires Play Billing" || bad "Flutter braintree_flutter_plus still fires Play Billing"
rm -rf "$D"
# iOS. A type, a local component or a place name called Braintree is not the payment SDK.
mk_bt_ios() {
  local d f; d="$(mktemp -d)"; f="$1"; shift; mkdir -p "$d/ios/App"
  printf '<plist><dict></dict></plist>' > "$d/ios/App/Info.plist"; printf '{}' > "$d/ios/App/PrivacyInfo.xcprivacy"
  printf '%s\n' "$@" > "$d/ios/App/$f"; echo "$d"
}
D="$(mk_bt_ios Town.swift 'import SwiftUI' 'struct BraintreeView: View { var body: some View { Text("Braintree") } }')"; OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-3.1.1-EXTERNAL-PAYMENT ' <<<"$OUT" && bad "The town name Braintree in UI text is not a payment SDK" || ok "The town name Braintree in UI text is not a payment SDK"
rm -rf "$D"
# An Ionic Native import path holds braintree/ after a slash and still fires.
D="$(mk_braintree '')"; rm -f "$D/package-lock.json"; mkdir -p "$D/src"; printf '%s' "import { Braintree } from '@ionic-native/braintree/ngx';" > "$D/src/pay.ts"; OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-PLAY-BILLING ' <<<"$OUT" && ok "Ionic Native braintree import still fires Play Billing" || bad "Ionic Native braintree import still fires Play Billing"
rm -rf "$D"
D="$(mk_bt_ios App.tsx "import BraintreeView from './BraintreeView';" 'export default BraintreeView;')"; OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-3.1.1-EXTERNAL-PAYMENT ' <<<"$OUT" && bad "A local BraintreeView component import is not a payment SDK" || ok "A local BraintreeView component import is not a payment SDK"
rm -rf "$D"
# Other @braintree/ helpers are not the payment SDK either.
D="$(mk_braintree '')"; printf '{"packages":{"node_modules/@braintree/browser-detection":{"version":"2.0.1"}}}' > "$D/package-lock.json"; OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-PLAY-BILLING ' <<<"$OUT" && bad "@braintree/browser-detection is not a payment SDK" || ok "@braintree/browser-detection is not a payment SDK"
rm -rf "$D"
# A striped background or table row is not the Stripe SDK.
D="$(mk_braintree '')"; rm -f "$D/package-lock.json"; mkdir -p "$D/android/app/src/main/java/t"; printf 'package t;\nimport t.background.StripesBackground;\n' > "$D/android/app/src/main/java/t/Queue.java"; OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-PLAY-BILLING ' <<<"$OUT" && bad "A StripesBackground class is not the Stripe SDK" || ok "A StripesBackground class is not the Stripe SDK"
rm -rf "$D"
D="$(mk_bt_ios List.swift 'import SwiftUI' 'struct StripedRow: View { var body: some View { Text("row") } }')"; OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-3.1.1-EXTERNAL-PAYMENT ' <<<"$OUT" && bad "A StripedRow view is not the Stripe SDK" || ok "A StripedRow view is not the Stripe SDK"
rm -rf "$D"
D="$(mk_bt_ios Pay.swift 'import StripePaymentSheet' 'let s = StripeAPI.defaultPublishableKey')"; OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-3.1.1-EXTERNAL-PAYMENT ' <<<"$OUT" && ok "StripePaymentSheet still fires external payment" || bad "StripePaymentSheet still fires external payment"
rm -rf "$D"

# 53 "renew automatically until cancelled" is a renewal notice, not an instruction to call.
D="$(mktemp -d)"
printf '{"name":"t"}' > "$D/package.json"
printf '<html><body>Your subscription renews automatically until cancelled in your store account settings.</body></html>' > "$D/index.html"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +BOTH-SUBSCRIPTION-HARD-CANCEL ' <<<"$OUT" && bad "Call inside automatically does not read as call to cancel" || ok "Call inside automatically does not read as call to cancel"
rm -rf "$D"

# 54 and 51, the two fixtures from #542. Prose about files is not a sensitive permission. READ_CONTACTS is.
mk_android_perm() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/android/app/src/main"
  printf '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><uses-permission android:name="android.permission.INTERNET"/>%s</manifest>' "$1" > "$d/android/app/src/main/AndroidManifest.xml"
  printf 'android { compileSdk 36 }\n' > "$d/android/app/build.gradle"
  echo "$d"
}
D="$(mk_android_perm '')"
printf '<html><body>%s</body></html>' "$(for i in $(seq 1 20); do printf 'Export the files. '; done)" > "$D/notes.html"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +ANDROID-USER-DATA-DISCLOSURE ' <<<"$OUT" && bad "#542 fixture A: prose about files stays silent" || ok "#542 fixture A: prose about files stays silent"
rm -rf "$D"
D="$(mk_android_perm '<uses-permission android:name="android.permission.READ_CONTACTS"/>')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'ANDROID-USER-DATA-DISCLOSURE' <<<"$OUT" && ok "#542 fixture B: READ_CONTACTS without disclosure fires" || bad "#542 fixture B: READ_CONTACTS without disclosure fires"
rm -rf "$D"

# 56 #542. Bundled web output under dist/ is a build artifact, not source.
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/web/dist/assets"
printf '<plist/>' > "$D/App/Info.plist"
printf 'const u="http://localhost:54321/auth/v1";\n' > "$D/web/dist/assets/index-abc123.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +APPLE-2\.1-STAGING-BACKEND ' <<<"$OUT" && bad "Bundled dist/ output is not scanned as source" || ok "Bundled dist/ output is not scanned as source"
rm -rf "$D"

# 57 targetSdk lives two levels down in every real project. The old ** glob never read android/app/build.gradle
D="$(mktemp -d)"; mkdir -p "$D/android/app/src/main"
printf '<manifest package="t"/>' > "$D/android/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 35 } buildTypes { release { minifyEnabled true } } }\n' > "$D/android/app/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^ +\[CRITICAL\] +GOOGLE-TARGET-API ' <<<"$OUT" && ok "targetSdk 35 two levels deep fires the API 36 floor" || bad "targetSdk 35 two levels deep fires the API 36 floor"
printf 'android { defaultConfig { targetSdk = 36 } buildTypes { release { isMinifyEnabled = true } } }\n' > "$D/android/app/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^ +\[CRITICAL\] +GOOGLE-TARGET-API ' <<<"$OUT" && bad "targetSdk 36 stays silent" || ok "targetSdk 36 stays silent"
rm -rf "$D"

# 57b The Android Gradle plugin also takes the target as a method call, targetSdkVersion(35). Unread, it left the
# check with no number to judge, and a build below the floor passed with no finding.
D="$(mktemp -d)"; mkdir -p "$D/android/app/src/main"
printf '<manifest package="t"/>' > "$D/android/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } } }\n' > "$D/android/app/build.gradle.kts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^ +\[CRITICAL\] +GOOGLE-TARGET-API +targetSdk is 35,' <<< "$OUT" && ok "targetSdkVersion(35) in the Kotlin DSL fires the API 36 floor" || bad "targetSdkVersion(35) in the Kotlin DSL fires the API 36 floor"
rm -f "$D/android/app/build.gradle.kts"
printf 'android {\n  defaultConfig {\n    targetSdkVersion ( 34 )\n  }\n  buildTypes { release { minifyEnabled true } }\n}\n' > "$D/android/app/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^ +\[CRITICAL\] +GOOGLE-TARGET-API +targetSdk is 34,' <<< "$OUT" && ok "targetSdkVersion ( 34 ) in Groovy, spaced, fires the API 36 floor" || bad "targetSdkVersion ( 34 ) in Groovy, spaced, fires the API 36 floor"
# compileSdkVersion(35) and minSdkVersion(24) are other settings. Only the target is read, and 36 meets the floor.
printf 'android { compileSdkVersion(35)\n defaultConfig { minSdkVersion(24)\n targetSdkVersion(36) } buildTypes { release { minifyEnabled true } } }\n' > "$D/android/app/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^ +\[CRITICAL\] +GOOGLE-TARGET-API ' <<< "$OUT" && bad "targetSdkVersion(36) beside compileSdkVersion(35) stays silent" || ok "targetSdkVersion(36) beside compileSdkVersion(35) stays silent"
# The API 37 checks read the same number, so the method call opens them too.
mkdir -p "$D/android/app/src/main/java/t"
printf 'val p = "android.permission.READ_CONTACTS"\n' > "$D/android/app/src/main/java/t/Src.kt"
printf 'android { defaultConfig { targetSdkVersion(37) } buildTypes { release { minifyEnabled true } } }\n' > "$D/android/app/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +GOOGLE-CONTACTS-PICKER-REQUIRED ' <<< "$OUT" && ok "targetSdkVersion(37) opens the API 37 contact-picker finding" || bad "targetSdkVersion(37) opens the API 37 contact-picker finding"
printf 'android { defaultConfig { targetSdkVersion(36) } buildTypes { release { minifyEnabled true } } }\n' > "$D/android/app/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +GOOGLE-CONTACTS-PICKER-REQUIRED ' <<< "$OUT" && bad "targetSdkVersion(36) keeps the API 37 contact-picker finding silent" || ok "targetSdkVersion(36) keeps the API 37 contact-picker finding silent"
rm -rf "$D"

# The method call is read only as a whole call, outside comments and strings and not inside a longer name.
D="$(mktemp -d)"; mkdir -p "$D/android/app/src/main"
printf '<manifest package="t"/>' > "$D/android/app/src/main/AndroidManifest.xml"
tsdk_case() {  # $1 label, $2 build file content, $3 expected read (empty means no finding), $4 file name
  rm -f "$D/android/app/build.gradle" "$D/android/app/build.gradle.kts"
  printf '%s\n' "$2" > "$D/android/app/${4:-build.gradle.kts}"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  if [ -n "$3" ]; then
    grep -Eq "^ +\[CRITICAL\] +GOOGLE-TARGET-API +targetSdk is $3," <<< "$OUT" && ok "$1" || bad "$1"
  else
    grep -Eq '^ +\[CRITICAL\] +GOOGLE-TARGET-API ' <<< "$OUT" && bad "$1" || ok "$1"
  fi
}
tsdk_case "a commented targetSdkVersion(36) does not hide targetSdkVersion(35)" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
// targetSdkVersion(36)
}' 35
tsdk_case "a block-commented targetSdkVersion(30) is not read" 'android { defaultConfig { minSdk = 24 } buildTypes { release { isMinifyEnabled = true } } }
/*
targetSdkVersion(30)
*/' ''
tsdk_case "targetSdkVersion(30) inside a string is not read" 'android { defaultConfig { minSdk = 24 } buildTypes { release { isMinifyEnabled = true } } }
val s = "targetSdkVersion(30)"' ''
tsdk_case "mytargetSdkVersion(30) is another name" 'android { defaultConfig { minSdk = 24 } buildTypes { release { isMinifyEnabled = true } } }
fun x() = mytargetSdkVersion(30)' ''
tsdk_case "targetSdkVersion(34 + 2) is an expression, not read as 34" 'android { defaultConfig { targetSdkVersion(34 + 2) } buildTypes { release { isMinifyEnabled = true } } }' ''
tsdk_case "targetSdkVersion(3_6) is not read as 3" 'android { defaultConfig { targetSdkVersion(3_6) } buildTypes { release { isMinifyEnabled = true } } }' ''
tsdk_case "a tab-spaced targetSdkVersion(35) is read" "android { defaultConfig { targetSdkVersion	(	35	) } buildTypes { release { isMinifyEnabled = true } } }" 35
tsdk_case "a quoted targetSdkVersion(37) does not hide targetSdkVersion(35)" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
val message = "please targetSdkVersion(37)"
}' 35
tsdk_case "a URL string before a real call on the same line keeps the call" 'android { defaultConfig { val url = "https://example.com"; targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } } }' 35
tsdk_case "a /* inside a string does not hide a later call" 'val glob = "src/*"
android { defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } } }' 35
tsdk_case "a call on a line inside a raw string does not hide targetSdkVersion(35)" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
val text = """
please targetSdkVersion(37)
"""
}' 35
tsdk_case "a call inside a slashy string does not hide targetSdkVersion(35)" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
def text = /please targetSdkVersion(37)/
}' 35 build.gradle
tsdk_case "a call inside a nested GString quote does not hide targetSdkVersion(35)" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
def text = "prefix ${String.valueOf("please targetSdkVersion(37)")} suffix"
}' 35 build.gradle
tsdk_case "a call inside a nested block comment does not hide targetSdkVersion(35)" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
/* outer /* inner */ targetSdkVersion(37) */
}' 35
tsdk_case "a call alone on a raw string line does not hide targetSdkVersion(35)" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
val text = """
targetSdkVersion(37)
"""
}' 35
tsdk_case "a Groovy triple-single-quoted call does not hide targetSdkVersion(35)" "android { defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
def text = '''
targetSdkVersion(37)
'''
}" 35 build.gradle
tsdk_case "a braced call in a slashy string does not hide targetSdkVersion(35)" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
def text = /{ targetSdkVersion(37) }/
}' 35 build.gradle
tsdk_case "a semicolon call inside a GString expression does not hide targetSdkVersion(35)" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
def text = "prefix ${String.valueOf("; targetSdkVersion(37)")} suffix"
}' 35 build.gradle
tsdk_case "division before a real call keeps the call" 'android { defaultConfig { def half = 10 / 2; targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } } }' 35 build.gradle
tsdk_case "a call in a multi-line slashy string does not hide targetSdkVersion(35)" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
def text = /hello
targetSdkVersion(37)
world/
}' 35 build.gradle
tsdk_case "a call after a quoted brace in a template does not hide targetSdkVersion(35)" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
val text = "${"}"}; targetSdkVersion(37)"
}' 35
tsdk_case "a call after an escaped triple quote does not hide targetSdkVersion(35)" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
def text = """hello \"""; targetSdkVersion(37); goodbye"""
}' 35 build.gradle
tsdk_case "a call in a pattern-operator slashy string does not hide targetSdkVersion(35)" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
def regex = ~/; targetSdkVersion(37)/
}' 35 build.gradle
tsdk_case "a call continued onto the next line of a string does not hide targetSdkVersion(35)" "android { defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } } }
def t = 'abc \\
targetSdkVersion(37)'" 35 build.gradle
tsdk_case "a real call with no targetSdk = form is still read" 'android { defaultConfig { minSdk = 24; targetSdkVersion(34) } buildTypes { release { isMinifyEnabled = true } } }' 34
tsdk_case "a dollar-slashy call does not hide targetSdkVersion(35)" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
def t = $/
{targetSdkVersion(37)}
/$
}' 35 build.gradle
tsdk_case "a decoy call alone in a string is never read as the target" 'android { defaultConfig { minSdk = 24 } buildTypes { release { isMinifyEnabled = true } } }
val t = "${"}"}; targetSdkVersion(30)"' ''
tsdk_case "a targetSdk = form wins over a method call" 'android {
    defaultConfig { targetSdk = 35 } buildTypes { release { isMinifyEnabled = true } }
android { defaultConfig { targetSdkVersion(37) } }
}' 35
tsdk_case "a Kotlin not-null division before a real call keeps the call" 'val seed: Int? = 10; val half = seed!! / 2
android { defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } } }' 35
tsdk_case "a Kotlin raw string ending in a backslash keeps a later call" 'val path = """C:\builds\"""
android { defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } } }' 35
tsdk_case "a Groovy comment holding /** keeps a later call" '/* Generated sources use generated/** globs. */
android { defaultConfig { targetSdkVersion(35) } buildTypes { release { minifyEnabled true } } }' 35 build.gradle
tsdk_case "an escaped dollar-slashy delimiter does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { minifyEnabled true } }
def example = $/
$/$$
targetSdkVersion(37)
/$
}' 35 build.gradle
tsdk_case "a slashy string after return does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { minifyEnabled true } }
def example = { -> return /Upgrade example:
targetSdkVersion(37)
/ }
}' 35 build.gradle
tsdk_case "a multi-line Kotlin template does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
val example = "${
    "sample"
}; targetSdkVersion(37)"
}' 35
tsdk_case "a call outside the android block is not read" 'android { defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } } }
targetSdkVersion(37)' 35
tsdk_case "a slashy string opened on the next line does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { minifyEnabled true } }
def example =
    /Upgrade example:
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case "a slashy string ending in an escaped slash does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { minifyEnabled true } }
def example = /Windows path \\/
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case "a raw string nested in a template does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
val example = """${"""
targetSdkVersion(37)
"""}"""
}' 35
tsdk_case "dollar-slashy interpolation does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { minifyEnabled true } }
def example = $/${'"'"'/$'"'"'}
targetSdkVersion(37)
/$
}' 35 build.gradle
tsdk_case "a comment in a template expression does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) } buildTypes { release { isMinifyEnabled = true } }
val example = "${ /* } */ "x; targetSdkVersion(37)" }"
}' 35
tsdk_case "a raw string nested in a template inside the android block does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) }
    val sampleBuild = """
        ${if (providers.gradleProperty("preview").isPresent) """
            targetSdkVersion(37)
        """ else ""}
    """
    buildTypes { release { isMinifyEnabled = true } }
}' 35
tsdk_case "a Groovy GString template inside the android block does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) }
    def note = "${ "x" + """
targetSdkVersion(37)
""" }"
    buildTypes { release { minifyEnabled true } }
}' 35 build.gradle
tsdk_case "a slashy string after else does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) }
    def notes = preview ? "" : null
    if (notes) { notes = "" } else /Upgrade notes:
targetSdkVersion(37)
/
    buildTypes { release { minifyEnabled true } }
}' 35 build.gradle
tsdk_case "a slashy string starting with an equals sign does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) }
    def rule = /=
targetSdkVersion(37)
/
    buildTypes { release { minifyEnabled true } }
}' 35 build.gradle
tsdk_case "a closure result divided by a number is not a slashy string" 'android {
    def libsKb = fileTree("libs").files.sum { it.length() } / 1024
    defaultConfig {
        targetSdkVersion Integer.parseInt(project.TARGET_SDK)
        /*
        targetSdkVersion(33)
        */
    }
    buildTypes { release { minifyEnabled true } }
}' '' build.gradle
tsdk_case "a postfix increment divided by a number is not a slashy string" 'android {
    def counter = 0
    def kb = counter++ / 1024
    defaultConfig {
        targetSdkVersion Integer.parseInt(project.TARGET_SDK)
        /*
        targetSdkVersion(33)
        */
    }
}' '' build.gradle
tsdk_case "a call result divided by a number is not a slashy string" 'android {
    def kb = file("libs.jar").length() / 1024
    defaultConfig {
        targetSdkVersion Integer.parseInt(project.TARGET_SDK)
        /*
        targetSdkVersion(33)
        */
    }
}' '' build.gradle
tsdk_case "an index result divided by a number is not a slashy string" 'android {
    def sizes = [4096]
    def kb = sizes[0] / 2
    defaultConfig {
        targetSdkVersion Integer.parseInt(project.TARGET_SDK)
        /*
        targetSdkVersion(33)
        */
    }
}' '' build.gradle
tsdk_case "a dollar-slashy command argument does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) }
    logger.lifecycle $/Upgrade instructions:
targetSdkVersion(37)
/$
}' 35 build.gradle
tsdk_case "a slashy string subtracted from a string does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) }
    def notes = file("notes.md").text - /Legacy instructions:
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case "a slashy string after case does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) }
    switch (flavor) {
        case /preview
targetSdkVersion(37)
/: println "preview"; break
    }
}' 35 build.gradle
tsdk_case "a slashy string after assert does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) }
    assert /checked
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case "a slashy string after in does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) }
    def hit = flavor in /preview
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case "a slash after a keyword member name opens a slashy string, as Groovy lexes it" 'def helper = [return: { text -> println text }]
android {
    defaultConfig { targetSdkVersion(35) }
    helper.return /{ targetSdkVersion(37) }/
}' 35 build.gradle
tsdk_case "a closed string resets the previous word so a later division stays division" 'def ignored() { return "12" / 2 }
android { defaultConfig { targetSdkVersion(35) } }
def ignored2() { return 12 / 2 }' 35 build.gradle
tsdk_case "a single-quoted Groovy string inside the android block does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) }
    def migrationExample = '"'"'{ targetSdkVersion(37) }'"'"'
}' 35 build.gradle
tsdk_case "a raw string ending in extra quotes does not expose a commented call" 'val releaseApi = 36
android {
    defaultConfig {
        buildConfigField("String", "ENV", """"production"""") /* Legacy:
        targetSdkVersion(33)
        */
        targetSdkVersion(releaseApi)
    }
}' ''
tsdk_case "a slashy string after a plus does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) }
    def notes = "Header: " + /Legacy:
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case "a slashy string after a comma does not expose a fake call" 'android {
    defaultConfig { targetSdkVersion(35) }
    def note = String.format("%s", /Upgrade notes:
targetSdkVersion(37)
/)
}' 35 build.gradle
tsdk_case 'a slashy string after ! does not expose a fake call' 'android {
    defaultConfig { targetSdkVersion(35) }
    def x = !/Legacy:
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case 'a slashy string after % does not expose a fake call' 'android {
    defaultConfig { targetSdkVersion(35) }
    def x = 5 % /Legacy:
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case 'a slashy string after & does not expose a fake call' 'android {
    defaultConfig { targetSdkVersion(35) }
    def x = 1 & /Legacy:
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case 'a slashy string after ( does not expose a fake call' 'android {
    defaultConfig { targetSdkVersion(35) }
    foo(/Legacy:
targetSdkVersion(37)
/)
}' 35 build.gradle
tsdk_case 'a slashy string after * does not expose a fake call' 'android {
    defaultConfig { targetSdkVersion(35) }
    def x = 2 * /Legacy:
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case 'a slashy string after : does not expose a fake call' 'android {
    defaultConfig { targetSdkVersion(35) }
    def m = [a: /Legacy:
targetSdkVersion(37)
/]
}' 35 build.gradle
tsdk_case 'a slashy string after ; does not expose a fake call' 'android {
    defaultConfig { targetSdkVersion(35) }
    def y = 1; /Legacy:
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case 'a slashy string after < does not expose a fake call' 'android {
    defaultConfig { targetSdkVersion(35) }
    def b = 1 < /Legacy:
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case 'a slashy string after > does not expose a fake call' 'android {
    defaultConfig { targetSdkVersion(35) }
    def b = 1 > /Legacy:
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case 'a slashy string after ? does not expose a fake call' 'android {
    defaultConfig { targetSdkVersion(35) }
    def b = c ? /Legacy:
targetSdkVersion(37)
/ : 0
}' 35 build.gradle
tsdk_case 'a slashy string after [ does not expose a fake call' 'android {
    defaultConfig { targetSdkVersion(35) }
    def l = [/Legacy:
targetSdkVersion(37)
/]
}' 35 build.gradle
tsdk_case 'a slashy string after ^ does not expose a fake call' 'android {
    defaultConfig { targetSdkVersion(35) }
    def b = 1 ^ /Legacy:
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case 'a slashy string after { does not expose a fake call' 'android {
    defaultConfig { targetSdkVersion(35) }
    def c = { /Legacy:
targetSdkVersion(37)
/ }
}' 35 build.gradle
tsdk_case 'a slashy string after | does not expose a fake call' 'android {
    defaultConfig { targetSdkVersion(35) }
    def b = 1 | /Legacy:
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case "a call alone on its own line is read" 'android {
    namespace = "com.example.app"
    defaultConfig {
        minSdk = 24
        targetSdkVersion(30)
    }
}' 30
tsdk_case "a call alone on its own line is read in Groovy" 'android {
    defaultConfig {
        minSdkVersion 24
        targetSdkVersion(30)
    }
}' 30 build.gradle
tsdk_case "a line comment holding a braced call is not read" 'android {
    defaultConfig {
        targetSdkVersion(35)
        // was: { targetSdkVersion(37) }
    }
}' 35
tsdk_case "the highest call wins over a lower flavor" 'android {
    defaultConfig {
        targetSdkVersion(35)
    }
    productFlavors {
        create("legacy") {
            targetSdkVersion(30)
        }
    }
}' 35
tsdk_case "a call after a long header is read" "/*
 * Copyright 2026 Example Corp. Licensed under the Apache License, Version 2.0 (the License);
 * you may not use this file except in compliance with the License. You may obtain a copy
 * of the License at http://www.apache.org/licenses/LICENSE-2.0 unless required by law.
 */
android {
    defaultConfig {
        targetSdkVersion(30)
    }
}" 30
tsdk_case "a division after a decrement is not a slashy string" 'android {
    defaultConfig { targetSdkVersion(35) }
    def i = 10
    def half = i-- / 2
    /*
    targetSdkVersion(37)
    */
}' 35 build.gradle
tsdk_case "a division right after a string is not a slashy string" 'android {
    defaultConfig { targetSdkVersion(35) }
    def dir = "build" / 2
    /*
    targetSdkVersion(37)
    */
}' 35 build.gradle
tsdk_case "a name starting with an underscore is one word" 'android {
    defaultConfig { targetSdkVersion(35) }
    def _in = 4096
    def kb = _in / 1024
    /*
    targetSdkVersion(37)
    */
}' 35 build.gradle
tsdk_case "a slashy string at the start of the file is blanked" '/android { defaultConfig { targetSdkVersion(37) } }/
android {
    defaultConfig { targetSdkVersion(35) }
}' 35 build.gradle
tsdk_case "code in a template across lines is blanked" 'android {
    defaultConfig { targetSdkVersion(35) }
    val notes = """
${
targetSdkVersion(37)
}
"""
}' 35
tsdk_case "a closure inside a template keeps the template open" 'android {
    defaultConfig { targetSdkVersion(35) }
    val tag = "v${ listOf(1).map { it }.joinToString("; targetSdkVersion(37) ") }"
}' 35
tsdk_case "a closure inside a template closes before the next line" 'android {
    val tag = "v${ listOf(1).map { it }.size }"
    defaultConfig { targetSdkVersion(35) }
}' 35
tsdk_case "a dollar sign in a single-quoted Groovy string is not a template" "android {
    def notes = '''
cost \${ is literal here
'''
    defaultConfig { targetSdkVersion(35) }
    def more = '''x'''
}" 35 build.gradle
tsdk_case "an escaped quote in a Kotlin string does not end it" 'android {
    defaultConfig { targetSdkVersion(35) }
    val q = "note \"; targetSdkVersion(37) \""
}' 35
tsdk_case "an escaped quote in a Kotlin char does not end it" "android {
    defaultConfig { val q = '\\''; targetSdkVersion(35) }
}" 35
tsdk_case "a dollar-slashy string with an escaped dollar ends at its close" 'def price = $/costs $$/$
android {
    defaultConfig { targetSdkVersion(35) }
}' 35 build.gradle
tsdk_case "names that only contain android are not the android block" 'android {
    defaultConfig { targetSdkVersion(35) }
}
androidComponents { onVariants { targetSdkVersion(37) } }
android_legacy { targetSdkVersion(37) }
my_android { targetSdkVersion(37) }
sample.android { targetSdkVersion(37) }' 35
tsdk_case "a dollar name containing android is not the android block" 'android {
    defaultConfig { targetSdkVersion(35) }
}
def $android = [:]
$android { targetSdkVersion(37) }' 35 build.gradle
tsdk_case "an android call nested in the android block keeps the block open" 'android {
    compileOptions { android { } }
    defaultConfig { targetSdkVersion(35) }
}' 35 build.gradle
tsdk_case "a block before the android block is not read" 'allprojects { afterEvaluate { targetSdkVersion(37) } }
android {
    defaultConfig { targetSdkVersion(35) }
}' 35 build.gradle
tsdk_case "a block after the android block is not read" 'android {
    defaultConfig { targetSdkVersion(35) }
}
tasks.register("legacy") { targetSdkVersion(37) }' 35
tsdk_case "a mention of android that is not a block opens nothing" 'println(android)
tasks { targetSdkVersion(37) }
android {
    defaultConfig { targetSdkVersion(35) }
}' 35 build.gradle
tsdk_case "an earlier closed block inside android keeps it open" 'android {
    buildFeatures { buildConfig = true }
    defaultConfig { targetSdkVersion(35) }
}' 35
tsdk_case "a longer name that starts with android is not the android block" 'def androidtargetSdkVersion = { int ignored -> }
android {
    defaultConfig {
        targetSdkVersion(35)
        androidtargetSdkVersion(37)
    }
}' 35 build.gradle
tsdk_case "a name that starts like android is not the android block" 'def androiX = { Closure ignored -> }
androiX { targetSdkVersion(37) }
android {
    defaultConfig { targetSdkVersion(35) }
}' 35 build.gradle
tsdk_case "a slashy string that starts a new statement is blanked" 'android {
    defaultConfig { targetSdkVersion(35) }
    def releaseNotes = {
        logger.lifecycle("Preparing release notes")
        /Upgrade instructions:
targetSdkVersion(37)
/
    }
}' 35 build.gradle
tsdk_case "a division continued inside parentheses is not a slashy string" 'android {
    defaultConfig { targetSdkVersion(35) }
    def kb = (count
        / 1024)
    /*
    targetSdkVersion(37)
    */
}' 35 build.gradle
tsdk_case "a line after an increment is a new statement" 'android {
    defaultConfig { targetSdkVersion(35) }
    def i = 1
    i++
    /Upgrade notes:
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case "a Unicode name is one word" 'android {
    def αin = 4096
    def kb = αin / 1024
    /*
    targetSdkVersion(37)
    */
    defaultConfig { targetSdkVersion(35) }
}' 35 build.gradle
tsdk_case "a name starting with a dollar sign is one word" 'android {
    def $in = 4096
    def kb = $in / 1024
    /*
    targetSdkVersion(37)
    */
    defaultConfig { targetSdkVersion(35) }
}' 35 build.gradle
tsdk_case "a Kotlin backtick name holding an apostrophe is a name" 'android {
    defaultConfig { val `owner'"'"'s tag` = 1; targetSdkVersion(35) }
}' 35
tsdk_case "a Kotlin backtick name holding a brace is a name" 'val `}` = 1
android {
    defaultConfig { targetSdkVersion(35) }
}' 35
tsdk_case "a Kotlin backtick name holding quotes is a name" 'val `"` = 1
val `'"'''"'` = 2
val `'"'"'${` = 3
android {
    defaultConfig { targetSdkVersion(35) }
}' 35
tsdk_case "a Groovy octal target is read as octal" 'android {
    defaultConfig { targetSdkVersion(043) }
}' 35 build.gradle
tsdk_case "a leading-zero number with 8 or 9 is not an octal target" 'android {
    defaultConfig { targetSdkVersion(35) }
    def legacy = { targetSdkVersion(039) }
}' 35 build.gradle
tsdk_case "a leading-zero target is not read in Kotlin" 'android {
    defaultConfig { targetSdkVersion(035) }
}' ''
tsdk_case "a division continued inside brackets is not a slashy string" 'android {
    defaultConfig { targetSdkVersion(35) }
    def sizes = [count
        / 1024]
    /*
    targetSdkVersion(37)
    */
}' 35 build.gradle
tsdk_case "a slashy string after a closed list starts a new statement" 'android {
    defaultConfig { targetSdkVersion(35) }
    def flavors = ["free", "paid"]
    /Upgrade notes:
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case "a slashy string in a closure passed as an argument starts a new statement" 'android {
    defaultConfig { targetSdkVersion(35) }
    tasks.register("notes", {
        logger.lifecycle("Preparing")
        /Upgrade notes:
targetSdkVersion(37)
/
    })
}' 35 build.gradle
tsdk_case "a word that starts a line ends the new statement" 'android {
    defaultConfig { targetSdkVersion(35) }
    def half = 4
    half / 2
    /*
    targetSdkVersion(37)
    */
}' 35 build.gradle
tsdk_case "a closing parenthesis that starts a line is an operand" 'android {
    defaultConfig { targetSdkVersion(35) }
    def kb = (count
    ) / 1024
    /*
    targetSdkVersion(37)
    */
}' 35 build.gradle
tsdk_case "a string closed after a template across lines is an operand" 'android {
    defaultConfig { targetSdkVersion(35) }
    def p = """${
        buildDir
    }""" / 2
    /*
    targetSdkVersion(37)
    */
}' 35 build.gradle
tsdk_case "a non-ASCII letter inside a name keeps it one word" 'android {
    defaultConfig { targetSdkVersion(35) }
    def maßin = 4096
    def kb = maßin / 1024
    /*
    targetSdkVersion(37)
    */
}' 35 build.gradle
tsdk_case "a non-ASCII digit inside a name keeps it one word" 'android {
    defaultConfig { targetSdkVersion(35) }
    def x٣in = 4096
    def kb = x٣in / 1024
    /*
    targetSdkVersion(37)
    */
}' 35 build.gradle
tsdk_case "a division on a new line with no closing slash after it is division" 'android {
    def kb = 4096
        / 1024
    defaultConfig { targetSdkVersion(35) }
}' 35 build.gradle
tsdk_case "a backslash line continuation keeps a division" 'android {
    def kb = 4096 \
        / 1024
    /*
    targetSdkVersion(37)
    */
    defaultConfig { targetSdkVersion(35) }
}' 35 build.gradle
tsdk_case "a slashy string in a parenthesized closure starts a new statement" 'android {
    defaultConfig { targetSdkVersion(35) }
    def notes = ({
        println "notes"
        /Upgrade notes:
targetSdkVersion(37)
/
    })()
}' 35 build.gradle
tsdk_case "a slashy string right inside a template is blanked" 'android {
    logger.lifecycle "${ /"/ }"
    defaultConfig { targetSdkVersion(35) }
}' 35 build.gradle
tsdk_case "a combining mark inside a name keeps it one word" 'android {
    defaultConfig { targetSdkVersion(35) }
    def ma'"$(printf '\xcc\x88')"'in = 4096
    def kb = ma'"$(printf '\xcc\x88')"'in / 1024
    /*
    targetSdkVersion(37)
    */
}' 35 build.gradle
tsdk_case "a Kotlin multi-dollar raw string keeps a single-dollar brace literal" 'android {
    val marker = $$"""Use ${ to start an expression"""
    defaultConfig { targetSdkVersion(35) }
}' 35
tsdk_case "a Kotlin multi-dollar string reads its own interpolation" 'android {
    defaultConfig { targetSdkVersion(35) }
    val m = $$"cost $${ "; targetSdkVersion(37) " } total"
}' 35
tsdk_case "a block comment inside an expression ends at its close" 'android {
    def x = 1 + /* note */ 2
    defaultConfig { targetSdkVersion(35) }
    /* see
    the notes */
}' 35 build.gradle
tsdk_case "a closure argument closes before a division in parentheses" 'android {
    defaultConfig { targetSdkVersion(35) }
    def r = compute({ it }
        / 2)
    /*
    targetSdkVersion(37)
    */
}' 35 build.gradle
tsdk_case "a call split across lines is read" 'android {
    defaultConfig {
        targetSdkVersion(
            30
        )
    }
}' 30
tsdk_case "an escaped dollar-slashy delimiter inside the string does not open a template" 'android {
    def example = $/The template marker is $/${/$
    defaultConfig { targetSdkVersion(35) }
}' 35 build.gradle
tsdk_case "a dollar name divided with no dollar-slashy close after it is division" 'android {
    def $ = 4096; def kb = $/1024
    defaultConfig { targetSdkVersion(35) }
}' 35 build.gradle
tsdk_case "a Kotlin interpolated backtick name holding a quote stays in the string" 'android { defaultConfig {
    val `"` = "x"
    val label = "$`"`"
    targetSdkVersion(35)
} }' 35
tsdk_case "a slashy string after yield is blanked" 'android {
    defaultConfig { targetSdkVersion(35) }
    def notes = switch (1) {
        case 1 -> { yield /Upgrade notes:
targetSdkVersion(37)
/ }
        default -> ""
    }
}' 35 build.gradle
tsdk_case "a currency sign can start a name" 'android {
    defaultConfig { targetSdkVersion(35) }
    def €in = 4096
    def kb = €in / 1024
    /*
    targetSdkVersion(37)
    */
}' 35 build.gradle
tsdk_case "a combining mark before android makes a longer name" 'def x́android = { Closure ignored -> }
x́android { targetSdkVersion(37) }
android {
    defaultConfig { targetSdkVersion(35) }
}' 35 build.gradle
tsdk_case "a dollar-slashy close followed by in leaves a keyword" 'android {
    defaultConfig { targetSdkVersion(35) }
    def m = $/x/$in /x
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case "an escaped dollar before a dollar-slashy close ends the string" 'def note = $/Price $$$/$
android { defaultConfig { targetSdkVersion(35) } }' 35 build.gradle
tsdk_case "a slashy string after a division sign is blanked" 'android {
    defaultConfig { targetSdkVersion(35) }
    def ratio = 4 / /xx
targetSdkVersion(37)
xx/.length()
}' 35 build.gradle
tsdk_case "a Kotlin not-null assertion before a division is not a slashy string" 'android {
    defaultConfig {
        val seed: Int? = 8
        val half = seed!! / run {
            targetSdkVersion(35)
            2
        } / 2
    }
}' 35
BIG="$(printf '%05000d' 0 | tr 0 9)"
tsdk_case "a 5000-digit number is skipped and the real call still read" "android {
    defaultConfig { targetSdkVersion($BIG) }
    defaultConfig { targetSdkVersion(35) }
}" 35 build.gradle
tsdk_case "a 5000-digit octal number is skipped and the real call still read" "android {
    defaultConfig { targetSdkVersion(0$(printf '%05000d' 0 | tr 0 7)) }
    defaultConfig { targetSdkVersion(35) }
}" 35 build.gradle
tsdk_case "a slashy quoted property name is blanked" 'android {
    defaultConfig { targetSdkVersion(35) }
    def props = [:]
    props./legacy:
targetSdkVersion(37)
/ = true
}' 35 build.gradle
tsdk_case "a Kotlin multi-dollar string keeps a single-dollar brace literal" 'android {
    val marker = $$"Use ${ to start an expression"
    defaultConfig { targetSdkVersion(35) }
}' 35
tsdk_case "a decimal number before a division is not a slashy opener" 'android {
    defaultConfig { targetSdkVersion(35) }
    def r = 4.5 / 2
    /*
    targetSdkVersion(37)
    */
}' 35 build.gradle
tsdk_case "a call after a member dot on the line before is not the target" 'android {
    defaultConfig {
        val preview = object {
            fun targetSdkVersion(n: Int) = n
        }
        preview.
            targetSdkVersion(37)
        targetSdkVersion(35)
    }
}' 35
tsdk_case "a slashy string after a null-safe attribute access is blanked" 'android {
    defaultConfig { targetSdkVersion(35) }
    def optional = null
    def sample = optional?.@/legacy:
targetSdkVersion(37)
/
}' 35 build.gradle
tsdk_case "an octal target with many leading zeros is read" 'android { defaultConfig { targetSdkVersion(00000043) } }' 35 build.gradle
tsdk_case "a six-digit value is read as a target" 'android {
    defaultConfig { targetSdkVersion(35) }
    def legacy = { targetSdkVersion(100000) }
}' '' build.gradle
tsdk_case "a seven-digit value is not an API level" 'android {
    defaultConfig { targetSdkVersion(35) }
    def legacy = { targetSdkVersion(1000000) }
}' 35 build.gradle
tsdk_case "a member call continued with a backslash is not the target" 'class Preview {
    int targetSdkVersion(int n) { n }
}
android {
    defaultConfig { targetSdkVersion(35) }
    def preview = new Preview()
    preview. \
        targetSdkVersion(37)
}' 35 build.gradle
tsdk_case "an android call on another object is not the android block" 'class Preview {
    fun targetSdkVersion(n: Int) = n
    fun android(block: Preview.() -> Unit) { block(this) }
}
val preview = Preview()
preview.
    android { targetSdkVersion(37) }
android { defaultConfig { targetSdkVersion(35) } }' 35
tsdk_case "a backtick property name before the android block keeps the block" 'val input = System.`in`
android { defaultConfig { targetSdkVersion(35) } }' 35
tsdk_case "a backtick property name right before the call keeps the call" 'android {
    defaultConfig {
        val input = System.`in`
        targetSdkVersion(35)
    }
}' 35
tsdk_case "a quoted property name before the android block keeps the block" "def input = System.'in'
android { defaultConfig { targetSdkVersion(35) } }" 35 build.gradle
tsdk_case "a dollar before a template is plain text" 'android {
    val s = "$${x}"
    defaultConfig { targetSdkVersion(35) }
}' 35
tsdk_case "a Groovy raw string closes at the first three quotes of a run" 'android {
    defaultConfig { targetSdkVersion(35) }
    logger."""lifecycle""""""Example:
targetSdkVersion(37)
"""
}' 35 build.gradle
tsdk_case "a Groovy method pointer call is not the target" 'class Preview {
    int targetSdkVersion(int n) { n }
}
android {
    defaultConfig { targetSdkVersion(35) }
    def preview = new Preview()
    preview.&
        targetSdkVersion(37)
}' 35 build.gradle
tsdk_case "a Groovy field access call is not the target" 'android {
    defaultConfig { targetSdkVersion(35) }
    preview.@
        targetSdkVersion(37)
}' 35 build.gradle
tsdk_case "a bitwise and on the line before still reads the call" 'android {
    defaultConfig {
        def mask = 1 &
        targetSdkVersion(35)
    }
}' 35 build.gradle
tsdk_case "a backtick name holding quotes is read whole inside a template" 'val `"""` = "label"
android {
    defaultConfig { targetSdkVersion(35) }
    val preview = """$$`"""`
targetSdkVersion(37)
"""
}' 35
tsdk_case "a Groovy raw string ending in four quotes keeps one as content" 'android { defaultConfig { def label = """release""""; targetSdkVersion(35) } }' 35 build.gradle
tsdk_case "a Groovy raw string ending in five quotes keeps two as content" 'android { defaultConfig { def label = """release"""""; targetSdkVersion(35) } }' 35 build.gradle
tsdk_case "a Groovy single raw string ending in four quotes keeps one as content" "android { defaultConfig { def label = '''release''''; targetSdkVersion(35) } }" 35 build.gradle
tsdk_case "a Groovy string close keeps the line break after it" 'android {
    defaultConfig {
        def label = "x"
        targetSdkVersion(35)
    }
}' 35 build.gradle
tsdk_case "a Kotlin raw string ending in six quotes keeps three as content" 'android {
    defaultConfig {
        val label = """release""""""
        targetSdkVersion(35)
    }
}' 35
tsdk_case "a three-dollar raw string keeps a two-dollar brace as content" 'val syntaxNote = $$$"""A shell expansion starts with ${"""
android { defaultConfig { targetSdkVersion(35) } }' 35
tsdk_case "an upper-case name like a keyword stays an operand before division" 'android {
    defaultConfig {
        def IN = 8
        def fraction = IN / 2
        targetSdkVersion(35)
        def q = fraction / 2
    }
}' 35 build.gradle
tsdk_case "a Groovy GString closes at the first three quotes of a run of four" 'android {
    defaultConfig {
        logger."""life${'"''"'}cycle""""ok"; targetSdkVersion(35)
    }
}' 35 build.gradle
tsdk_case "a Groovy GString with a dollar name closes at the first three quotes" 'android {
    defaultConfig {
        def p = "cycle"
        logger."""life$p""""ok"; targetSdkVersion(35)
    }
}' 35 build.gradle
tsdk_case "a Groovy method reference call is not the target" 'class Preview { int targetSdkVersion(int n) { n } }
android {
    defaultConfig {
        targetSdkVersion(35)
        def preview = new Preview()
        preview::
            targetSdkVersion(37)
    }
}' 35 build.gradle
tsdk_case "a colon in a ternary on the line before still reads the call" 'android {
    defaultConfig {
        def x = true ? 1 :
        targetSdkVersion(35)
    }
}' 35 build.gradle
tsdk_case "a call after a dot and explicit type arguments is not the target" 'class Preview {
    public <T> T targetSdkVersion(T n) { n }
}
def releaseApi = 36
android {
    defaultConfig {
        targetSdkVersion(releaseApi)
        def preview = new Preview()
        preview.<Integer>\
            targetSdkVersion(35)
    }
}' '' build.gradle
tsdk_case "a closure field called after a spaced dot and @ is not the target" 'def releaseApi = 36
android {
    defaultConfig {
        targetSdkVersion(releaseApi)
        preview. @\
            targetSdkVersion(35)
    }
}' '' build.gradle
tsdk_case "a comparison on the line before still reads the call" 'android {
    defaultConfig {
        def big = a < b && c >
        targetSdkVersion(35)
    }
}' 35 build.gradle
tsdk_case "an annotation on the line before still reads the call" 'android {
    defaultConfig {
        @SuppressWarnings("x")
        targetSdkVersion(35)
    }
}' 35 build.gradle
tsdk_case "a Groovy identifier made of dollars before a GString is not a multi-dollar string" 'def $$ = { x -> x }
android {
    defaultConfig { targetSdkVersion(35) }
    $$"${ """
targetSdkVersion(37)
""" }"
}' 35 build.gradle
tsdk_case "a letter-number name before division is an operand" 'android {
    def Ⅰin = 4096
    def kb = Ⅰin / 1024
    defaultConfig { targetSdkVersion(35) }
    def q = kb / 2
}' 35 build.gradle
tsdk_case "a call after type arguments holding a long comment is not the target" 'class Preview {
    public <T> T targetSdkVersion(T n) { n }
}
def releaseApi = 36
android {
    defaultConfig {
        targetSdkVersion(releaseApi)
        def preview = new Preview()
        preview.<Integer /* xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx */>\
            targetSdkVersion(35)
    }
}' '' build.gradle
tsdk_case "a call holding the digit nine is read" 'android { defaultConfig { targetSdkVersion(29) } }' 29
tsdk_case "a tab-indented call is read" 'android {
	defaultConfig {
		targetSdkVersion(35)
	}
}' 35
# Inputs that tell the reader apart from a changed copy of it (#2447). Each one failed a mutant that survived.
tsdk_case "a Groovy triple-single string with a dollar ends at a run of four quotes" "android { defaultConfig { def x = '''a\$b''''; targetSdkVersion(35) } }" 35 build.gradle
tsdk_case "a lambda after an empty android block is not the android block" 'android {}
{ targetSdkVersion(37) }
android { defaultConfig { targetSdkVersion(35) } }' 35
tsdk_case "a doubled dollar before an interpolated backtick name keeps the string" 'android { defaultConfig { val s = "$$`a"b`"; targetSdkVersion(35) } }' 35
tsdk_case "a doubled dollar before a template brace keeps the string" 'android { defaultConfig { val s = "$${1}"; targetSdkVersion(35) } }' 35
# A module file in the scanned project never runs in place of the standard library.
D2="$(mktemp -d)"; mkdir -p "$D2/android/app/src/main"
printf '<manifest package="t"/>' > "$D2/android/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion(35) } }\n' > "$D2/android/app/build.gradle.kts"
printf 'open(%s, "w").close()\n' "'$D2/ran'" > "$D2/unicodedata.py"
OUT="$(cd "$D2" && bash "$GUARD" "$D2" 2>&1)"
[ -e "$D2/ran" ] && bad "a project unicodedata.py is never imported" || ok "a project unicodedata.py is never imported"
grep -Eq '^ +\[CRITICAL\] +GOOGLE-TARGET-API +targetSdk is 35,' <<< "$OUT" && ok "the call is still read beside a project unicodedata.py" || bad "the call is still read beside a project unicodedata.py"
rm -rf "$D2"
# The highest target across modules wins, whichever module is read last.
for order in "36 30" "30 36"; do
  set -- $order
  rm -f "$D/android/app/build.gradle" "$D/android/app/build.gradle.kts"; mkdir -p "$D/android/lib"
  printf 'android {\n    defaultConfig { targetSdkVersion(%s) }\n}\n' "$1" > "$D/android/app/build.gradle"
  printf 'android {\n    defaultConfig { targetSdkVersion(%s) }\n}\n' "$2" > "$D/android/lib/build.gradle"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -Eq '^ +\[CRITICAL\] +GOOGLE-TARGET-API ' <<< "$OUT" && bad "the highest call across modules wins ($order)" || ok "the highest call across modules wins ($order)"
  rm -rf "$D/android/lib"
done
rm -rf "$D"

# 58 Play Billing Library 7 dependency fires the v8 floor, 8 stays silent
D="$(mktemp -d)"; mkdir -p "$D/app/src/main/java/t"
printf '<manifest package="t"/>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 36 } buildTypes { release { minifyEnabled true } } }\ndependencies { implementation "com.android.billingclient:billing-ktx:7.1.1" }\n' > "$D/app/build.gradle"
printf 'val c = BillingClient.newBuilder(ctx)\n' > "$D/app/src/main/java/t/Pay.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^ +\[CRITICAL\] +GOOGLE-PLAY-BILLING-V8-REQUIRED ' <<<"$OUT" && ok "Billing Library 7 fires the v8 floor" || bad "Billing Library 7 fires the v8 floor"
sed -i.bak 's/billing-ktx:7.1.1/billing-ktx:8.0.0/' "$D/app/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^ +\[CRITICAL\] +GOOGLE-PLAY-BILLING-V8-REQUIRED ' <<<"$OUT" && bad "Billing Library 8 stays silent" || ok "Billing Library 8 stays silent"
rm -rf "$D"

# 59 READ_MEDIA_IMAGES without the photo picker surfaces the declaration, with the picker it stays silent
D="$(mktemp -d)"; mkdir -p "$D/app/src/main/java/t"
printf '<manifest><uses-permission android:name="android.permission.READ_MEDIA_IMAGES"/></manifest>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 36 } buildTypes { release { minifyEnabled true } } }\n' > "$D/app/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-PHOTO-VIDEO-PERMISSIONS-DECLARATION' <<<"$OUT" && ok "READ_MEDIA_IMAGES without a picker surfaces the declaration" || bad "READ_MEDIA_IMAGES without a picker surfaces the declaration"
printf 'val p = registerForActivityResult(PickVisualMedia()) {}\n' > "$D/app/src/main/java/t/Pick.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-PHOTO-VIDEO-PERMISSIONS-DECLARATION' <<<"$OUT" && bad "READ_MEDIA_IMAGES with the photo picker stays silent" || ok "READ_MEDIA_IMAGES with the photo picker stays silent"
rm -rf "$D"

# 60 an AccountManager import with no declared permission is not a data-collection signal
D="$(mktemp -d)"; mkdir -p "$D/app/src/main/java/t"
printf '<manifest><uses-permission android:name="android.permission.INTERNET"/></manifest>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 36 } buildTypes { release { minifyEnabled true } } }\n' > "$D/app/build.gradle"
printf 'import android.accounts.AccountManager\n// ContactsContract is not used here\n' > "$D/app/src/main/java/t/A.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'ANDROID-USER-DATA-DISCLOSURE' <<<"$OUT" && bad "Symbol in an import without a declared permission stays silent" || ok "Symbol in an import without a declared permission stays silent"
rm -rf "$D"

# 61 src/dist is an Android product-flavor source set and must be scanned, web/dist is build output and must not
D="$(mktemp -d)"; mkdir -p "$D/app/src/main" "$D/app/src/dist/java/t"
printf '<manifest package="t"/>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 36 } buildTypes { release { minifyEnabled true } } }\n' > "$D/app/build.gradle"
printf 'import com.stripe.android.Stripe\n' > "$D/app/src/dist/java/t/Pay.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-PLAY-BILLING' <<<"$OUT" && ok "Stripe inside a src/dist flavor tree is still seen" || bad "Stripe inside a src/dist flavor tree is still seen"
rm -rf "$D"

# 62 a privacy manifest whose root is an array fires through the guard, never a silent pass
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/App/Info.plist"
printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><array/></plist>' > "$D/App/PrivacyInfo.xcprivacy"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q 'APPLE-MANIFEST-UNREADABLE' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "Array-root manifest blocks" || bad "Array-root manifest blocks (rc=$RC)"
rm -rf "$D"

# ===== Issue #610. The hook payload parser must be JSON-aware. Real Claude Code payloads below =====
# (.tool_input.command inside JSON). The old regex truncated at an escaped quote and left \n literal.
BS='\'
P_QUOTED='{"tool_name":"Bash","tool_input":{"command":"cd '"$BS"'"$CLAUDE_PROJECT_DIR/apps/app'"$BS"'" && npx eas submit --platform ios"}}'
P_CONT='{"tool_input":{"command":"npx eas '"$BS$BS$BS"'n  submit --platform ios"}}'
P_TWOCMD='{"tool_input":{"command":"echo eas'"$BS"'nsubmit --platform ios"}}'
P_TABCRLF='{"tool_input":{"command":"npx'"$BS"'teas'"$BS"'tsubmit --platform ios'"$BS"'r'"$BS"'n"}}'
P_QUOTED_CONT='{"tool_input":{"command":"cd '"$BS"'"$CLAUDE_PROJECT_DIR/apps/app'"$BS"'" && npx eas '"$BS$BS$BS"'n submit --platform ios"}}'
P_QUOTED_TEST='{"tool_input":{"command":"cd '"$BS"'"$HOME/my app'"$BS"'" && npm test"}}'
P_COMMITMSG='{"tool_input":{"command":"git commit -m '"$BS"'"docs: note that eas submit needs a profile'"$BS"'""}}'

# 63 a quoted path before the submit command must still be scanned
D="$(mk_ios_bad)"
OUT="$(printf '%s' "$P_QUOTED" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-1 quoted path before eas submit is scanned" || bad "610-1 quoted path before eas submit is scanned (rc=$RC bytes=${#OUT})"
rm -rf "$D"

# 64 a backslash-newline continuation must not hide the trigger
D="$(mk_ios_bad)"
OUT="$(printf '%s' "$P_CONT" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-2 line continuation before submit is scanned" || bad "610-2 line continuation before submit is scanned (rc=$RC bytes=${#OUT})"
rm -rf "$D"

# 65 a bare newline separates commands. "eas" on one line and "submit" on the next is NOT a submit
D="$(mk_ios_bad)"
OUT="$(printf '%s' "$P_TWOCMD" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ -z "$OUT" ] && [ "$RC" -eq 0 ] && ok "610-3 trigger split across two commands is never invented" || bad "610-3 trigger split across two commands is never invented (rc=$RC bytes=${#OUT})"
rm -rf "$D"

# 66 on a block in hook mode the report reaches stderr (the only stream Claude Code shows on exit 2)
D="$(mk_ios_bad)"
ERR="$(printf '{"tool_input":{"command":"fastlane deliver --submit"}}' | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1 >/dev/null)"; RC=$?
grep -q 'BLOCKED' <<<"$ERR" && grep -q 'CRITICAL' <<<"$ERR" && [ "$RC" -eq 2 ] && ok "610-4 hook-mode block report is on stderr" || bad "610-4 hook-mode block report is on stderr (rc=$RC bytes=${#ERR})"
rm -rf "$D"

# 67 a passing hook-mode scan keeps its report on stdout, and stderr stays quiet
D="$(mk_ios_clean)"
STDOUT="$(printf '{"tool_input":{"command":"fastlane deliver --submit"}}' | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>/dev/null)"; RC=$?
ERR="$(printf '{"tool_input":{"command":"fastlane deliver --submit"}}' | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1 >/dev/null)"
grep -q 'Summary\.' <<<"$STDOUT" && [ "$RC" -eq 0 ] && ! grep -q 'Summary\.' <<<"$ERR" && ok "610-5 hook-mode pass report stays on stdout" || bad "610-5 hook-mode pass report stays on stdout (rc=$RC)"
rm -rf "$D"

# 68 standalone mode is unchanged. the report is on stdout even when it blocks
D="$(mk_ios_bad)"
STDOUT="$(bash "$GUARD" "$D" 2>/dev/null)"; RC=$?
grep -q 'BLOCKED' <<<"$STDOUT" && [ "$RC" -eq 2 ] && ok "610-6 standalone block report stays on stdout" || bad "610-6 standalone block report stays on stdout (rc=$RC)"
rm -rf "$D"

# 69 CRLF inside the command and a tab between the words are folded, the trigger still matches
D="$(mk_ios_bad)"
OUT="$(printf '%s' "$P_TABCRLF" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-7 tabs and CRLF inside the command still match" || bad "610-7 tabs and CRLF inside the command still match (rc=$RC bytes=${#OUT})"
rm -rf "$D"

# 70 without jq the fallback decoder still handles the quoted path (a vendored copy on a runner without jq)
D="$(mk_ios_bad)"
NOJQ="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil python3 xmllint dirname basename date; do p="$([ "$b" = python3 ] && pyenv which python3 2>/dev/null || command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$NOJQ/$b"; done
OUT="$(printf '%s' "$P_QUOTED" | PATH="$NOJQ" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-8 quoted path is scanned without jq on PATH" || bad "610-8 quoted path is scanned without jq on PATH (rc=$RC bytes=${#OUT})"
rm -rf "$D" "$NOJQ"

# 71 without jq AND python3 the last-resort decoder still unescapes the quoted path and the continuation
D="$(mk_ios_bad)"
NOJQ="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil xmllint dirname basename date; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$NOJQ/$b"; done
OUT="$(printf '%s' "$P_QUOTED_CONT" | PATH="$NOJQ" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-9 quoted path plus continuation is scanned with neither jq nor python3" || bad "610-9 quoted path plus continuation is scanned with neither jq nor python3 (rc=$RC bytes=${#OUT})"
rm -rf "$D" "$NOJQ"

# 72 a payload with the command at the top level (older hook shape) is still read
D="$(mk_ios_bad)"
OUT="$(printf '{"command":"fastlane pilot upload"}' | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-10 top-level command key is read" || bad "610-10 top-level command key is read (rc=$RC bytes=${#OUT})"
rm -rf "$D"

# 73 malformed JSON payload fails open, silently
OUT="$(printf '{"tool_input":{"command":"fastlane deliver' | bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && [ -z "$OUT" ] && ok "610-11 malformed payload fails open silently" || bad "610-11 malformed payload fails open silently (rc=$RC out=$OUT)"

# 74 a non-string command (object) fails open, silently
OUT="$(printf '{"tool_input":{"command":{"nested":true}}}' | bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && [ -z "$OUT" ] && ok "610-12 non-string command fails open silently" || bad "610-12 non-string command fails open silently (rc=$RC out=$OUT)"

# 75 a quoted non-submit command stays silent (decoding must not widen the trigger)
OUT="$(printf '%s' "$P_QUOTED_TEST" | bash "$GUARD" 2>&1)"; RC=$?
[ -z "$OUT" ] && [ "$RC" -eq 0 ] && ok "610-13 quoted non-submit command stays silent" || bad "610-13 quoted non-submit command stays silent (rc=$RC out=$OUT)"

# 76 the trigger phrase inside a commit message is scanned on the conservative side, never a silent skip.
# The scan on a clean project must exit 0, so a commit message never blocks anyone.
D="$(mk_ios_clean)"
OUT="$(printf '%s' "$P_COMMITMSG" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && ok "610-14 trigger phrase inside a commit message never blocks a clean project" || bad "610-14 trigger phrase inside a commit message never blocks a clean project (rc=$RC)"
rm -rf "$D"

# 77 a 200KB payload with the command at the end is decoded and scanned
D="$(mk_ios_bad)"
PAD="$(head -c 200000 /dev/zero | tr '\0' 'x')"
OUT="$(printf '{"tool_input":{"description":"%s","command":"npx eas submit --platform ios"}}' "$PAD" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-15 large payload is decoded and scanned" || bad "610-15 large payload is decoded and scanned (rc=$RC bytes=${#OUT})"
rm -rf "$D"

# ===== Issue #610. Counterexamples, pinned =====
NOTOOLS="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil xmllint dirname basename date; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$NOTOOLS/$b"; done
NOJQ="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil python3 xmllint dirname basename date; do p="$([ "$b" = python3 ] && pyenv which python3 2>/dev/null || command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$NOJQ/$b"; done
P_ESCBS='{"tool_input":{"command":"gradlew '"$BS$BS$BS$BS$BS"'nbundleRelease"}}'
P_BSSPACE='{"tool_input":{"command":"npx eas '"$BS$BS"' '"$BS"'nsubmit --platform ios"}}'
P_META_OK='{"meta":{"command":"eas submit"},"tool_input":{"command":"ls"}}'
P_META_BROKEN='{"meta":{"command":"eas submit"},"tool_input":{"command":"ls"},BROKEN'
P_FALSE='{"tool_input":{"command":false},"command":"fastlane pilot upload"}'
P_UESC='{"tool_input":{"command":"'"$BS"'u0065as submit --platform ios"}}'

# 78 two backslashes before a newline are an escaped backslash plus a separator, not a continuation
D="$(mk_ios_bad)"
OUT="$(printf '%s' "$P_ESCBS" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ -z "$OUT" ] && [ "$RC" -eq 0 ] && ok "610-16 escaped backslash before a newline is not folded" || bad "610-16 escaped backslash before a newline is not folded (rc=$RC bytes=${#OUT})"
rm -rf "$D"

# 79 a backslash followed by a space and then a newline is not a continuation either
D="$(mk_ios_bad)"
OUT="$(printf '%s' "$P_BSSPACE" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ -z "$OUT" ] && [ "$RC" -eq 0 ] && ok "610-17 backslash space newline is not folded" || bad "610-17 backslash space newline is not folded (rc=$RC bytes=${#OUT})"
rm -rf "$D"

# 80 a trigger under a sibling key never wins over tool_input.command, on every tier
D="$(mk_ios_bad)"
for tier in "$PATH" "$NOJQ" "$NOTOOLS"; do
  OUT="$(printf '%s' "$P_META_OK" | PATH="$tier" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  [ -z "$OUT" ] && [ "$RC" -eq 0 ] && ok "610-18 sibling command key is ignored (tier=${tier##*/})" || bad "610-18 sibling command key is ignored (tier=${tier##*/} rc=$RC bytes=${#OUT})"
done
rm -rf "$D"

# 81 a malformed payload with a trigger under a sibling key stays silent when a real parser is installed
D="$(mk_ios_bad)"
for tier in "$PATH" "$NOJQ"; do
  OUT="$(printf '%s' "$P_META_BROKEN" | PATH="$tier" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  [ -z "$OUT" ] && [ "$RC" -eq 0 ] && ok "610-19 malformed payload never scans a sibling key (tier=${tier##*/})" || bad "610-19 malformed payload never scans a sibling key (tier=${tier##*/} rc=$RC bytes=${#OUT})"
done
rm -rf "$D"

# 82 a non-string tool_input.command falls through to the top-level command identically on jq and python3
D="$(mk_ios_bad)"
for tier in "$PATH" "$NOJQ"; do
  OUT="$(printf '%s' "$P_FALSE" | PATH="$tier" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-20 false tool_input.command falls through to top-level (tier=${tier##*/})" || bad "610-20 false tool_input.command falls through to top-level (tier=${tier##*/} rc=$RC bytes=${#OUT})"
done
rm -rf "$D"

# 83 an ASCII unicode escape in the command is read on every tier, including the no-tools fallback
D="$(mk_ios_bad)"
for tier in "$PATH" "$NOJQ" "$NOTOOLS"; do
  OUT="$(printf '%s' "$P_UESC" | PATH="$tier" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-21 unicode-escaped trigger is read (tier=${tier##*/})" || bad "610-21 unicode-escaped trigger is read (tier=${tier##*/} rc=$RC bytes=${#OUT})"
done
rm -rf "$D"

# 84 the three tiers agree byte for byte on the two payloads from the issue
D="$(mk_ios_bad)"
for p in "$P_QUOTED" "$P_CONT"; do
  A="$(printf '%s' "$p" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1 | grep -E '^  \[|^Summary\.|^BLOCKED')"
  B="$(printf '%s' "$p" | PATH="$NOJQ" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1 | grep -E '^  \[|^Summary\.|^BLOCKED')"
  C="$(printf '%s' "$p" | PATH="$NOTOOLS" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1 | grep -E '^  \[|^Summary\.|^BLOCKED')"
  [ -n "$A" ] && [ "$A" = "$B" ] && [ "$B" = "$C" ] && ok "610-22 tiers agree on an issue payload" || bad "610-22 tiers agree on an issue payload (jq=${#A} py=${#B} none=${#C})"
done
rm -rf "$D"

# 85 there is no stdin cap. a 34MB valid payload with the command up front is read and scanned
D="$(mk_ios_bad)"
BIG="$(mktemp)"; { printf '{"tool_input":{"command":"npx eas submit --platform ios","description":"'; head -c 34000000 /dev/zero | tr '\0' 'x'; printf '"}}'; } > "$BIG"
OUT="$(CLAUDE_PROJECT_DIR="$D" bash "$GUARD" < "$BIG" 2>&1)"; RC=$?; rm -f "$BIG"
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-23 34MB valid payload is read and scanned" || bad "610-23 34MB valid payload is read and scanned (rc=$RC bytes=${#OUT})"
rm -rf "$D"
rm -rf "$NOTOOLS" "$NOJQ"

# ===== Issue #610. Reporter persona findings, pinned =====
P_ECHO='{"tool_input":{"command":"echo '"$BS"'"eas submit --platform ios'"$BS"'""}}'
P_GREP='{"tool_input":{"command":"grep -rn '"'"'eas submit'"'"' docs/"}}'
P_COMMENT='{"tool_input":{"command":"ls -la # then npx eas submit --platform ios"}}'
P_COMMENT_ECHO='{"tool_input":{"command":"echo hi # then npx eas submit --platform ios"}}'
P_SHC='{"tool_input":{"command":"bash -c '"$BS"'"npx eas submit --platform ios'"$BS"'""}}'
P_CD_APP='{"tool_input":{"command":"cd '"$BS"'"$CLAUDE_PROJECT_DIR/apps/app'"$BS"'" && npx eas submit --platform ios"}}'
P_CD_REL='{"tool_input":{"command":"cd apps/app; eas submit -p ios --latest"}}'
P_CD_OUT='{"tool_input":{"command":"cd /tmp && npx eas submit --platform ios"}}'
P_BOM="$(printf '\357\273\277')"'{"tool_input":{"command":"fastlane pilot upload"}}'

mk_expo_mono() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/apps/app/ios/App" "$d/apps/kiosk/ios/Kiosk" "$d/node_modules/x"
  printf '{"name":"root","workspaces":["apps/*"]}' > "$d/package.json"
  printf '{"expo":{"name":"app"}}' > "$d/apps/app/app.json"
  printf '<plist><dict></dict></plist>' > "$d/apps/app/ios/App/Info.plist"
  printf 'import CoreLocation\nlet m=CLLocationManager()\nlet u="https://staging.example.com"\n' > "$d/apps/app/ios/App/A.swift"
  printf '<plist><dict><key>NSLocationWhenInUseUsageDescription</key><string>Show stores</string><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$d/apps/kiosk/ios/Kiosk/Info.plist"
  printf '%s' "$PLIST_EMPTY" > "$d/apps/kiosk/ios/Kiosk/PrivacyInfo.xcprivacy"
  printf 'import StoreKit\nlet policy="https://kiosk.example.io/privacy-policy"\n' > "$d/apps/kiosk/ios/Kiosk/K.swift"
  echo "$d"
}

# 86 echo of the trigger text is not a submit
OUT="$(printf '%s' "$P_ECHO" | bash "$GUARD" 2>&1)"; RC=$?
[ -z "$OUT" ] && [ "$RC" -eq 0 ] && ok "610-24 echo of the trigger text stays silent" || bad "610-24 echo of the trigger text stays silent (rc=$RC bytes=${#OUT})"

# 87 grep for the trigger text is not a submit
OUT="$(printf '%s' "$P_GREP" | bash "$GUARD" 2>&1)"; RC=$?
[ -z "$OUT" ] && [ "$RC" -eq 0 ] && ok "610-25 grep for the trigger text stays silent" || bad "610-25 grep for the trigger text stays silent (rc=$RC bytes=${#OUT})"

# 88 a trailing comment is blanked only behind a text-only command. behind anything else it scans on the
# conservative side (a comment can start inside a quoted wrapper argument) and a clean project still passes.
D="$(mk_ios_clean)"
OUT="$(printf '%s' "$P_COMMENT_ECHO" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ -z "$OUT" ] && [ "$RC" -eq 0 ] && ok "610-26 comment behind echo stays silent" || bad "610-26 comment behind echo stays silent (rc=$RC bytes=${#OUT})"
OUT="$(printf '%s' "$P_COMMENT" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && ok "610-26 comment behind ls scans and a clean project passes" || bad "610-26 comment behind ls scans and a clean project passes (rc=$RC)"
rm -rf "$D"

# 89 a submit wrapped in bash -c "..." is still a submit and is scanned
D="$(mk_ios_bad)"
OUT="$(printf '%s' "$P_SHC" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-27 submit inside bash -c is scanned" || bad "610-27 submit inside bash -c is scanned (rc=$RC bytes=${#OUT})"
rm -rf "$D"

# 90 a leading cd into an app inside the project scopes the scan to that app, quoted and relative forms
D="$(mk_expo_mono)"
for p in "$P_CD_APP" "$P_CD_REL"; do
  OUT="$(printf '%s' "$p" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  grep -q "^Project\. .*/apps/app$" <<<"$OUT" && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-28 leading cd scopes the scan to the app" || bad "610-28 leading cd scopes the scan to the app (rc=$RC)"
done
rm -rf "$D"

# 91 a leading cd outside the project root is ignored and the root is scanned
D="$(mk_expo_mono)"
OUT="$(printf '%s' "$P_CD_OUT" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q "^Project\. $D$" <<<"$OUT" && ok "610-29 cd outside the project root is ignored" || bad "610-29 cd outside the project root is ignored (rc=$RC)"
rm -rf "$D"

# 92 a UTF-8 BOM before the payload is read on every tier
D="$(mk_ios_bad)"
NOTOOLS="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil xmllint dirname basename date; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$NOTOOLS/$b"; done
NOJQ="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil python3 xmllint dirname basename date; do p="$([ "$b" = python3 ] && pyenv which python3 2>/dev/null || command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$NOJQ/$b"; done
for tier in "$PATH" "$NOJQ" "$NOTOOLS"; do
  OUT="$(printf '%s' "$P_BOM" | PATH="$tier" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-30 BOM payload is read (tier=${tier##*/})" || bad "610-30 BOM payload is read (tier=${tier##*/} rc=$RC bytes=${#OUT})"
done
rm -rf "$D" "$NOTOOLS" "$NOJQ"

# ===== Issue #610. Hook-contract persona findings, pinned =====
P_MCP='{"hook_event_name":"PreToolUse","tool_name":"mcp__some__runner","tool_input":{"command":"eas submit --platform ios"}}'
P_EDIT='{"hook_event_name":"PreToolUse","tool_name":"Edit","tool_input":{"file_path":"x.md","new_string":"run eas submit"},"command":"eas submit --platform ios"}'
P_NUL='{"tool_name":"Bash","tool_input":{"command":"./gradlew '"$BS"'u0000 bundleRelease"}}'

# 93 a payload from any tool other than Bash is never scanned, even when it carries a command key
D="$(mk_ios_bad)"
for p in "$P_MCP" "$P_EDIT"; do
  OUT="$(printf '%s' "$p" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  [ -z "$OUT" ] && [ "$RC" -eq 0 ] && ok "610-31 non-Bash tool payload stays silent" || bad "610-31 non-Bash tool payload stays silent (rc=$RC bytes=${#OUT})"
done
rm -rf "$D"

# 94 a 5MB payload that is valid JSON with the command up front is scanned, well under the cap
D="$(mk_ios_bad)"
BIG="$(mktemp)"; { printf '{"tool_name":"Bash","tool_input":{"command":"npx eas submit --platform ios","description":"'; head -c 5000000 /dev/zero | tr '\0' 'x'; printf '"}}'; } > "$BIG"
OUT="$(CLAUDE_PROJECT_DIR="$D" bash "$GUARD" < "$BIG" 2>&1)"; RC=$?; rm -f "$BIG"
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-32 5MB valid payload is scanned" || bad "610-32 5MB valid payload is scanned (rc=$RC bytes=${#OUT})"
rm -rf "$D"

# 95 a NUL byte inside the command never leaks a bash warning to stderr on a pass
D="$(mk_ios_clean)"
ERR="$(printf '%s' "$P_NUL" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1 >/dev/null)"; RC=$?
[ "$RC" -eq 0 ] && [ -z "$ERR" ] && ok "610-33 NUL byte in the command keeps stderr empty on a pass" || bad "610-33 NUL byte in the command keeps stderr empty on a pass (rc=$RC err=${ERR:0:80})"
rm -rf "$D"

# ===== Issue #610. Pinned. A submit can never hide in quotes =====
P_QSUB='{"tool_input":{"command":"eas '"$BS"'"submit'"$BS"'" --platform ios"}}'
P_SEMI_SHC='{"tool_input":{"command":"true;bash -c '"'"'eas submit --platform ios'"'"'"}}'
P_PY_OS='{"tool_input":{"command":"python3 -c '"'"'import os; os.system('"$BS"'"eas submit --platform ios'"$BS"'")'"'"'"}}'
P_SUBST='{"tool_input":{"command":"x='"$BS"'"$(bash -c '"'"'npx eas submit --platform ios'"'"')'"$BS"'""}}'
P_ABS_SH='{"tool_input":{"command":"/bin/sh -c '"'"'eas submit --platform ios'"'"'"}}'
P_TWO_CD='{"tool_input":{"command":"cd apps/app && cd ../kiosk && npx eas submit --platform ios"}}'
P_TWO_DOCS='{"tool_input":{"command":"eas submit --platform ios"}} {"tool_input":{"command":"echo"}}'
P_NESTED_TN='{"metadata":{"tool_name":"Edit"},"tool_name":"Bash","tool_input":{"command":"fastlane pilot upload"}}'
NOJQ="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil python3 xmllint dirname basename date; do p="$([ "$b" = python3 ] && pyenv which python3 2>/dev/null || command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$NOJQ/$b"; done

# 96 a submit is scanned however it is quoted or wrapped
D="$(mk_ios_bad)"
for p in "$P_QSUB" "$P_SEMI_SHC" "$P_PY_OS" "$P_SUBST" "$P_ABS_SH"; do
  OUT="$(printf '%s' "$p" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-34 quoted or wrapped submit is scanned" || bad "610-34 quoted or wrapped submit is scanned (rc=$RC bytes=${#OUT} payload=${p:0:60})"
done
rm -rf "$D"

# 97 two cd's in one command never scope the scan. the root is scanned as before
D="$(mk_expo_mono)"
OUT="$(printf '%s' "$P_TWO_CD" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q "^Project\. $D$" <<<"$OUT" && ok "610-35 two cd's fall back to the project root" || bad "610-35 two cd's fall back to the project root (rc=$RC)"
rm -rf "$D"

# 98 two concatenated JSON documents are not one payload. silent on jq and on python3
D="$(mk_ios_bad)"
for tier in "$PATH" "$NOJQ"; do
  OUT="$(printf '%s' "$P_TWO_DOCS" | PATH="$tier" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  [ -z "$OUT" ] && [ "$RC" -eq 0 ] && ok "610-36 concatenated documents stay silent (tier=${tier##*/})" || bad "610-36 concatenated documents stay silent (tier=${tier##*/} rc=$RC bytes=${#OUT})"
done
rm -rf "$D"

# 99 a nested metadata tool_name never masks the real top-level Bash tool_name on the JSON tiers
D="$(mk_ios_bad)"
for tier in "$PATH" "$NOJQ"; do
  OUT="$(printf '%s' "$P_NESTED_TN" | PATH="$tier" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-37 nested tool_name does not mask Bash (tier=${tier##*/})" || bad "610-37 nested tool_name does not mask Bash (tier=${tier##*/} rc=$RC bytes=${#OUT})"
done
rm -rf "$D" "$NOJQ"

# ===== Issue #610. Portability persona. the no-tools unescape must stay linear =====
# 100 a 300KB command reaches the no-tools tier and is unescaped and scanned in seconds, not minutes
D="$(mk_ios_bad)"
NOTOOLS="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil xmllint dirname basename date; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$NOTOOLS/$b"; done
BIG="$(mktemp)"; { printf '{"tool_input":{"command":"npx eas submit --platform ios && echo '; head -c 300000 /dev/zero | tr '\0' 'x'; printf '"}}'; } > "$BIG"
T0=$(date +%s); OUT="$(PATH="$NOTOOLS" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" < "$BIG" 2>&1)"; RC=$?; T1=$(date +%s); rm -f "$BIG"
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && [ $((T1-T0)) -lt 20 ] && ok "610-38 300KB command is scanned on the no-tools tier in $((T1-T0))s" || bad "610-38 300KB command is scanned on the no-tools tier (rc=$RC secs=$((T1-T0)) bytes=${#OUT})"
rm -rf "$D" "$NOTOOLS"

# ===== Issue #610. Fuzz persona. a present but broken parser never disables the guard =====
mk_broken_tool_path() {  # $1 = name of the tool to break, everything else real, jq and python3 otherwise absent
  local d; d="$(mktemp -d)"
  for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil xmllint dirname basename date; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$d/$b"; done
  printf '#!/bin/sh\necho "xcrun: error: invalid active developer path" >&2\nexit 1\n' > "$d/$1"; chmod +x "$d/$1"
  echo "$d"
}
P_FF='{"tool_input":{"command":"eas'"$BS"'fsubmit --platform ios"}}'
P_NESTED_TI='{"command":"ls","tool_input":{"env":{"x":"y"},"command":"eas submit --platform ios"}}'

# 101 the macOS python3 stub (no Command Line Tools) or a stale pyenv shim must fall through, never silence the guard
D="$(mk_ios_bad)"
for tool in python3 jq; do
  BROKEN="$(mk_broken_tool_path "$tool")"
  OUT="$(printf '%s' "$P_QUOTED" | PATH="$BROKEN" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-39 broken $tool on PATH falls through and the submit is scanned" || bad "610-39 broken $tool on PATH falls through and the submit is scanned (rc=$RC bytes=${#OUT})"
  rm -rf "$BROKEN"
done
rm -rf "$D"

# 102 a form feed between the tool and the verb is whitespace on every tier
D="$(mk_ios_bad)"
NOTOOLS="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil xmllint dirname basename date; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$NOTOOLS/$b"; done
for tier in "$PATH" "$NOTOOLS"; do
  OUT="$(printf '%s' "$P_FF" | PATH="$tier" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-40 form feed separator is read (tier=${tier##*/})" || bad "610-40 form feed separator is read (tier=${tier##*/} rc=$RC bytes=${#OUT})"
done

# 103 a nested object ahead of the command key inside tool_input does not fool the no-tools tier
OUT="$(printf '%s' "$P_NESTED_TI" | PATH="$NOTOOLS" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-41 nested object inside tool_input is skipped over" || bad "610-41 nested object inside tool_input is skipped over (rc=$RC bytes=${#OUT})"
rm -rf "$D" "$NOTOOLS"

# ===== Issue #610. an inert text command cannot smuggle a submit =====
P_ECHO_SUBST='{"tool_input":{"command":"echo '"$BS"'"$(eas submit --platform ios)'"$BS"'""}}'
P_ECHO_PIPE='{"tool_input":{"command":"echo '"$BS"'"eas submit --platform ios'"$BS"'" | sh"}}'
P_GIT_ALIAS='{"tool_input":{"command":"git -c alias.ship='"'"'!npx eas submit --platform ios'"'"' ship"}}'
P_GIT_MSG='{"tool_input":{"command":"git commit -m '"$BS"'"docs: note that eas submit needs a profile'"$BS"'""}}'

# 104 a submit inside a command substitution, a pipe, or a git alias behind an inert-looking command is scanned
D="$(mk_ios_bad)"
for p in "$P_ECHO_SUBST" "$P_ECHO_PIPE" "$P_GIT_ALIAS"; do
  OUT="$(printf '%s' "$p" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-42 smuggled submit behind a text command is scanned" || bad "610-42 smuggled submit behind a text command is scanned (rc=$RC bytes=${#OUT} payload=${p:0:60})"
done
rm -rf "$D"

# 105 a plain echo of the trigger with no substitution, pipe, or separator is still silent
OUT="$(printf '%s' "$P_ECHO" | bash "$GUARD" 2>&1)"; RC=$?
[ -z "$OUT" ] && [ "$RC" -eq 0 ] && ok "610-43 plain echo of the trigger stays silent" || bad "610-43 plain echo of the trigger stays silent (rc=$RC bytes=${#OUT})"

# 106 git is no longer inert (aliases and exec flags run commands). a commit message scans and a clean project passes
D="$(mk_ios_clean)"
OUT="$(printf '%s' "$P_GIT_MSG" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && ok "610-44 git commit message scans and a clean project passes" || bad "610-44 git commit message scans and a clean project passes (rc=$RC)"
rm -rf "$D"

# ===== Issue #610. a parser that passes its probe but fails for real falls through =====
mk_shim_path() {  # $1 tool name to shim, $2 shim body, $3 = jq|python3|none to keep real on PATH besides the shim
  local d; d="$(mktemp -d)"
  for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil xmllint dirname basename date; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$d/$b"; done
  [ "$3" = jq ] && ln -s "$(command -v jq)" "$d/jq"; [ "$3" = python3 ] && ln -s "$(pyenv which python3 2>/dev/null || command -v python3)" "$d/python3"
  rm -f "$d/$1"; printf '%s\n' "$2" > "$d/$1"; chmod +x "$d/$1"
  echo "$d"
}
P_UNI='{"tool_input":{"command":"cd apps/caf\xc3\xa9 && npx eas submit --platform ios"}}'

# 107 a jq that answers the probe but dies on real input falls through to python3 and the submit is scanned
D="$(mk_ios_bad)"
SHIM="$(mk_shim_path jq '#!/bin/sh
[ "$1" = "-n" ] && exit 0
echo "jq: error: segfault" >&2; exit 2' python3)"
OUT="$(printf '%s' "$P_QUOTED" | PATH="$SHIM" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-45 jq that fails on real input falls through" || bad "610-45 jq that fails on real input falls through (rc=$RC bytes=${#OUT})"
rm -rf "$SHIM"

# 108 a python3 that answers the probe but dies on real input falls through to the regex tier and the submit is scanned
SHIM="$(mk_shim_path python3 '#!/bin/sh
[ "$2" = "pass" ] && exit 0
echo "Fatal Python error" >&2; exit 1' none)"
OUT="$(printf '%s' "$P_QUOTED" | PATH="$SHIM" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-46 python3 that fails on real input falls through" || bad "610-46 python3 that fails on real input falls through (rc=$RC bytes=${#OUT})"
rm -rf "$SHIM"

# 109 a genuinely invalid payload rejected by python3 stays silent (rejection is authoritative, not a crash)
SHIM="$(mk_shim_path jq '#!/bin/sh
exit 2' python3)"
OUT="$(printf '{"tool_input":{"command":"fastlane deliver' | PATH="$SHIM" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ -z "$OUT" ] && [ "$RC" -eq 0 ] && ok "610-47 python3 rejecting invalid JSON stays silent" || bad "610-47 python3 rejecting invalid JSON stays silent (rc=$RC bytes=${#OUT})"
rm -rf "$SHIM"

# 110 PYTHONIOENCODING=ascii never drops a command with a non-ASCII path on the python3 tier
NOJQ="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil python3 xmllint dirname basename date; do p="$([ "$b" = python3 ] && pyenv which python3 2>/dev/null || command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$NOJQ/$b"; done
OUT="$(printf "$P_UNI" | PYTHONIOENCODING=ascii PATH="$NOJQ" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-48 non-ASCII path survives PYTHONIOENCODING=ascii" || bad "610-48 non-ASCII path survives PYTHONIOENCODING=ascii (rc=$RC bytes=${#OUT})"
rm -rf "$NOJQ"

# 111 with no report buffer available the pass report stays on stdout and a block still puts its reason on stderr
# Where sandbox-exec works every ascg-report write is refused, so the report really degrades. Elsewhere it is buffered as usual.
L610="$(mktemp -d)"; L610="$(cd "$L610" && pwd -P)/calls.log"; : > "$L610"
SHIM="$(mk_shim_path mktemp "#!/bin/sh
printf '%s\\n' \"\$*\" >> \"$L610\"
case \"\$1\" in */ascg-report.*) exit 1 ;; esac
exec $(command -v mktemp) \"\$@\"" jq)"; ln -s "$(pyenv which python3 2>/dev/null || command -v python3)" "$SHIM/python3"
P610='(version 1)(allow default)(deny file-write* (regex #"/ascg-report\."))'
SB610=""; command -v sandbox-exec >/dev/null 2>&1 && sandbox-exec -p "$P610" /usr/bin/true 2>/dev/null && SB610=1
run610() { if [ -n "$SB610" ]; then sandbox-exec -p "$P610" /usr/bin/env PATH="$SHIM" CLAUDE_PROJECT_DIR="$1" bash "$GUARD"; else PATH="$SHIM" CLAUDE_PROJECT_DIR="$1" bash "$GUARD"; fi; }
ERR="$(printf '{"tool_input":{"command":"fastlane deliver --submit"}}' | run610 "$D" 2>&1 >/dev/null)"; RC=$?
grep -q '^BLOCKED\.' <<<"$ERR" && [ "$RC" -eq 2 ] && ok "610-49 degraded routing still puts the block reason on stderr" || bad "610-49 degraded routing still puts the block reason on stderr (rc=$RC err=${ERR:0:80})"
if [ -n "$SB610" ]; then
  grep -q 'no temp file available for buffering' <<<"$ERR" && ok "610-49b the block really took the unbuffered path" || bad "610-49b the block really took the unbuffered path (err=${ERR:0:120})"
fi
rm -rf "$D"; : > "$L610"
D="$(mk_ios_clean)"
STDOUT="$(printf '{"tool_input":{"command":"fastlane deliver --submit"}}' | run610 "$D" 2>/dev/null)"; RC=$?
grep -q 'Summary\.' <<<"$STDOUT" && [ "$RC" -eq 0 ] && ok "610-50 degraded routing keeps the pass report on stdout" || bad "610-50 degraded routing keeps the pass report on stdout (rc=$RC bytes=${#STDOUT})"
if [ -n "$SB610" ]; then
  P610T="$(dirname "$L610")/ascg-report.probe"
  ! sandbox-exec -p "$P610" /bin/sh -c ": > '$P610T'" 2>/dev/null && grep -q -- '^-d ' "$L610" && ok "610-50b the pass report had no buffer it could write" || bad "610-50b the pass report had no buffer it could write (calls. $(tr '\n' '|' < "$L610"))"
fi
rm -rf "$D" "$SHIM" "$(dirname "$L610")"

# ===== Issue #610. a backslash before a letter is the letter =====
P_LETTER_ESC='{"tool_input":{"command":"eas s'"$BS$BS"'ubmit --platform ios"}}'
P_CONT_ESC='{"tool_input":{"command":"eas '"$BS$BS$BS"'n'"$BS$BS"'submit --platform ios"}}'

# 112 eas s\ubmit and a continuation followed by \submit are both plain eas submit to the shell, and are scanned
D="$(mk_ios_bad)"
for p in "$P_LETTER_ESC" "$P_CONT_ESC"; do
  OUT="$(printf '%s' "$p" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-51 letter escape inside the verb is scanned" || bad "610-51 letter escape inside the verb is scanned (rc=$RC bytes=${#OUT} payload=${p:0:60})"
done
rm -rf "$D"

# ===== Issue #610. A heredoc body is data unless an interpreter consumes it =====
P_HD_GH='{"tool_input":{"command":"gh pr create --title x --body-file - <<'"$BS"'"EOF'"$BS"'"'"$BS"'nFixes the guard so npx eas submit --platform ios is scanned.'"$BS"'nEOF"}}'
P_HD_CAT='{"tool_input":{"command":"cat > notes.md <<EOF'"$BS"'nrun npx eas submit --platform ios later'"$BS"'nEOF"}}'
P_HD_BASH='{"tool_input":{"command":"bash <<EOF'"$BS"'nnpx eas submit --platform ios'"$BS"'nEOF"}}'
P_HD_PIPE='{"tool_input":{"command":"cat <<EOF | sh'"$BS"'nnpx eas submit --platform ios'"$BS"'nEOF"}}'
P_HD_DOCKER='{"tool_input":{"command":"docker exec build sh <<'"'"'EOF'"'"''"$BS"'nfastlane pilot upload'"$BS"'nEOF"}}'
P_HD_THEN='{"tool_input":{"command":"cat > x.txt <<EOF'"$BS"'nhello'"$BS"'nEOF'"$BS"'nnpx eas submit --platform ios"}}'

# 113 a heredoc handed to gh or cat is prose, not a submit
D="$(mk_ios_bad)"
for p in "$P_HD_GH" "$P_HD_CAT"; do
  OUT="$(printf '%s' "$p" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  [ -z "$OUT" ] && [ "$RC" -eq 0 ] && ok "610-52 heredoc prose behind gh or cat stays silent" || bad "610-52 heredoc prose behind gh or cat stays silent (rc=$RC bytes=${#OUT} payload=${p:0:50})"
done

# 114 a heredoc handed to an interpreter, directly, through a pipe, or inside docker exec, is scanned
for p in "$P_HD_BASH" "$P_HD_PIPE" "$P_HD_DOCKER"; do
  OUT="$(printf '%s' "$p" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-53 heredoc fed to an interpreter is scanned" || bad "610-53 heredoc fed to an interpreter is scanned (rc=$RC bytes=${#OUT} payload=${p:0:50})"
done

# 115 a real submit on the line after a heredoc terminator is still scanned
OUT="$(printf '%s' "$P_HD_THEN" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q 'App Store Compliance Guard' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "610-54 submit after a heredoc terminator is scanned" || bad "610-54 submit after a heredoc terminator is scanned (rc=$RC bytes=${#OUT})"
rm -rf "$D"

# ===== Issue #612. Sibling apps in a monorepo are scanned on their own, deep apps are detected =====
# apps/app is broken (no usage description, Stripe without StoreKit). apps/kiosk is clean and carries the mitigations.
mk_pooled_mono() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/apps/app/ios/App" "$d/apps/kiosk/ios/Kiosk" "$d/node_modules/x"
  printf '{"name":"root","workspaces":["apps/*"]}' > "$d/package.json"
  printf '{"expo":{"name":"app"}}' > "$d/apps/app/app.json"
  printf '<plist><dict></dict></plist>' > "$d/apps/app/ios/App/Info.plist"
  printf 'import CoreLocation\nimport Stripe\nlet m=CLLocationManager()\n' > "$d/apps/app/ios/App/A.swift"
  printf '{"expo":{"name":"kiosk"}}' > "$d/apps/kiosk/app.json"
  printf '<plist><dict><key>NSLocationWhenInUseUsageDescription</key><string>Show stores</string><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$d/apps/kiosk/ios/Kiosk/Info.plist"
  printf '%s' "$PLIST_EMPTY" > "$d/apps/kiosk/ios/Kiosk/PrivacyInfo.xcprivacy"
  printf 'import StoreKit\nlet iap="react-native-iap"\nlet policy="https://kiosk.example.io/privacy-policy"\nfunc restorePurchases(){}\n' > "$d/apps/kiosk/ios/Kiosk/K.swift"
  echo "$d"
}
# An Xcode project seven levels down. The old platform switch stopped at depth 4 and reported iOS=0.
mk_deep_ios() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/a/b/c/d/e/ios/Acme.xcodeproj" "$d/a/b/c/d/e/ios/Acme"
  printf 'X=1;\n' > "$d/a/b/c/d/e/ios/Acme.xcodeproj/project.pbxproj"
  printf '<plist><dict></dict></plist>' > "$d/a/b/c/d/e/ios/Acme/Info.plist"
  printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$d/a/b/c/d/e/ios/Acme/A.swift"
  echo "$d"
}
# One app whose own ios/ and android/ folders each carry project markers. Those are parts of the app, never sibling apps.
mk_nested_native() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/App.xcworkspace" "$d/ios/App" "$d/android/app/src/main"
  printf '{"expo":{"name":"one"}}' > "$d/app.json"
  printf "platform :ios, '15.0'\n" > "$d/ios/Podfile"
  printf '<plist><dict></dict></plist>' > "$d/ios/App/Info.plist"
  printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$d/ios/App/A.swift"
  printf "include ':app'\n" > "$d/android/settings.gradle"
  printf '<manifest xmlns:android="http://schemas.android.com/apk/res/android"></manifest>' > "$d/android/app/src/main/AndroidManifest.xml"
  echo "$d"
}
# Two native projects side by side, one per platform, with no marker at the root.
mk_two_native() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios-app/App.xcodeproj" "$d/ios-app/App" "$d/android-app/app/src/main"
  printf 'X=1;\n' > "$d/ios-app/App.xcodeproj/project.pbxproj"
  printf '<plist><dict></dict></plist>' > "$d/ios-app/App/Info.plist"
  printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$d/ios-app/App/A.swift"
  printf "include ':app'\n" > "$d/android-app/settings.gradle"
  printf '<manifest><uses-permission android:name="android.permission.ACCESS_BACKGROUND_LOCATION"/></manifest>' > "$d/android-app/app/src/main/AndroidManifest.xml"
  echo "$d"
}
# A Swift package library next to one app. A library is not an app and never gets its own section.
mk_app_plus_lib() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/apps/app/ios/App" "$d/packages/kit/Sources/Kit"
  printf '{"expo":{"name":"app"}}' > "$d/apps/app/app.json"
  printf '<plist><dict></dict></plist>' > "$d/apps/app/ios/App/Info.plist"
  printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$d/apps/app/ios/App/A.swift"
  printf '// swift-tools-version:5.9\nimport PackageDescription\nlet package = Package(name: "Kit")\n' > "$d/packages/kit/Package.swift"
  printf 'public let k = 1\n' > "$d/packages/kit/Sources/Kit/K.swift"
  echo "$d"
}
P_ROOT_SUBMIT='{"tool_input":{"command":"npx eas submit --platform ios"}}'

# 116 a clean sibling app never vouches for a broken one. each app root is scanned on its own
D="$(mk_pooled_mono)"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
NCRIT="$(grep -c '^  \[CRITICAL\] ' <<<"$OUT")"
[ "$RC" -eq 2 ] && [ "$NCRIT" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$OUT" && grep -q 'EXTERNAL-PAYMENT' <<<"$OUT" && ok "612-1 sibling app cannot vouch for a broken app" || bad "612-1 sibling app cannot vouch for a broken app (rc=$RC criticals=$NCRIT)"
grep -q "^Project\. $D$" <<<"$OUT" && [ "$(grep -c '^App\. ' <<<"$OUT")" -eq 2 ] && ok "612-2 monorepo report keeps the root Project line and adds one App section per root" || bad "612-2 monorepo report keeps the root Project line and adds one App section per root"
# the findings sit under the app they belong to, never under the clean sibling
APP_SECTION="$(echo "$OUT" | awk '/^App\. .*\/apps\/app$/{p=1;next} /^App\. /{p=0} p')"
KIOSK_SECTION="$(echo "$OUT" | awk '/^App\. .*\/apps\/kiosk$/{p=1;next} /^App\. |^Summary\.|^== Regulatory/{p=0} p')"
grep -q '\[CRITICAL\]' <<<"$APP_SECTION" && ! grep -q '\[CRITICAL\]' <<<"$KIOSK_SECTION" && ok "612-3 findings sit under their own app section" || bad "612-3 findings sit under their own app section"
rm -rf "$D"

# 117 in hook mode the per-app report is buffered and a block goes to stderr in full
D="$(mk_pooled_mono)"
ERR="$(mktemp)"; STDOUT="$(printf '%s' "$P_ROOT_SUBMIT" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>"$ERR")"; RC=$?
[ "$RC" -eq 2 ] && [ -z "$STDOUT" ] && [ "$(grep -c '^App\. ' "$ERR")" -eq 2 ] && grep -q 'BLOCKED' "$ERR" && ok "612-4 hook mode block carries both app sections on stderr" || bad "612-4 hook mode block carries both app sections on stderr (rc=$RC stdout=${#STDOUT})"
rm -rf "$D" "$ERR"

# 118 a leading cd into one app still scopes the scan to that app alone, no App sections
D="$(mk_pooled_mono)"
OUT="$(printf '%s' "$P_CD_REL" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
grep -q "^Project\. .*/apps/app$" <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "612-5 cd into an app scopes to that app with a plain report" || bad "612-5 cd into an app scopes to that app with a plain report (rc=$RC)"
rm -rf "$D"

# 119 an Xcode project six levels down is still an iOS target
D="$(mk_deep_ios)"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q 'Platforms\. iOS=1' <<<"$OUT" && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "612-6 Xcode project seven levels down is detected as iOS" || bad "612-6 Xcode project seven levels down is detected as iOS (rc=$RC)"
rm -rf "$D"

# 120 an app's own ios/ and android/ folders are parts of that app, so a single-app project keeps the plain report
D="$(mk_nested_native)"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^Project\. $D$" <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && grep -q 'Platforms\. iOS=1 Android=1' <<<"$OUT" && ok "612-7 nested ios and android folders never split one app" || bad "612-7 nested ios and android folders never split one app (rc=$RC)"
rm -rf "$D"

# 121 two native projects side by side each get their own section and their own platform line
D="$(mk_two_native)"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$(grep -c '^App\. ' <<<"$OUT")" -eq 2 ] && grep -q 'GOOGLE-PERM-BACKGROUND-LOCATION' <<<"$OUT" && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "612-8 side by side native projects are scanned separately" || bad "612-8 side by side native projects are scanned separately (rc=$RC)"
IOS_SECTION="$(echo "$OUT" | awk '/^App\. .*\/ios-app$/{p=1;next} /^App\. |^Summary\.|^== Regulatory/{p=0} p')"
grep -q 'Platforms\. iOS=1 Android=0' <<<"$IOS_SECTION" && ok "612-9 each section reports its own platforms" || bad "612-9 each section reports its own platforms"
rm -rf "$D"

# 122 a Swift package library next to one app is not a second app. one root means the plain whole-tree report
D="$(mk_app_plus_lib)"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^Project\. $D$" <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "612-10 a library package never becomes an app section" || bad "612-10 a library package never becomes an app section (rc=$RC)"
rm -rf "$D"

# 123 a binary file is still skipped by the source scan
D="$(mk_ios_clean)"
printf 'fixed-odds\000\000betting\000' > "$D/App/blob.plist"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
! grep -q 'GAMBLING' <<<"$OUT" && [ "$RC" -eq 0 ] && ok "612-11 binary files never feed the source scan" || bad "612-11 binary files never feed the source scan (rc=$RC)"
rm -rf "$D"

# 124 a symbol in one file and its mitigation in another still pair up
D="$(mk_ios_clean)"
printf '<plist><dict><key>CFBundleURLSchemes</key><array><string>acme</string></array></dict></plist>' > "$D/App/Scheme.plist"
printf 'let x = "https://acme.example.io/.well-known/apple-app-site-association"\n' > "$D/App/C.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
! grep -q 'UNSAFE-DEEPLINK' <<<"$OUT" && [ "$RC" -eq 0 ] && ok "612-12 a mitigation in another file still pairs with its trigger" || bad "612-12 a mitigation in another file still pairs with its trigger (rc=$RC)"
rm -rf "$D"
# The app side of Universal Links is the associated domains entitlement. The apple-app-site-association file is on the website.
# Only the entitlements a Release configuration of the app target signs with count. dl_pbx DIR DEBUG RELEASE [RELEASE-EXTRA].
DL_SCHEME='<plist><dict><key>CFBundleURLTypes</key><array><dict><key>CFBundleURLSchemes</key><array><string>acme</string></array></dict></array></dict></plist>'
DL_AL='<plist><dict><key>com.apple.developer.associated-domains</key><array><string>applinks:acme.example.io</string></array></dict></plist>'
dl_app() {
  local d; d="$(mk_ios_clean)"
  printf '%s' "$DL_SCHEME" > "$d/App/Info.plist"
  echo "$d"
}
dl_pbx() {
  mkdir -p "$1/App.xcodeproj"
  printf '// !$*UTF8*$!\n{\n objects = {\n  P1 = {isa = PBXProject; buildConfigurationList = PL; mainGroup = G0; };\n  G0 = {isa = PBXGroup; children = (G1, ); sourceTree = "<group>"; };\n  G1 /* Config */ = {isa = PBXGroup; children = (F1 /* Release.xcconfig */, ); path = Config; sourceTree = "<group>"; };\n  F1 = {isa = PBXFileReference; path = Release.xcconfig; sourceTree = "<group>"; };\n  PL = {isa = XCConfigurationList; buildConfigurations = (PD, PR, ); };\n  PD = {isa = XCBuildConfiguration; buildSettings = {SDKROOT = iphoneos; }; name = Debug; };\n  PR = {isa = XCBuildConfiguration; buildSettings = {SDKROOT = iphoneos; }; name = Release; };\n  T1 /* App */ = {isa = PBXNativeTarget; buildConfigurationList = TL; name = App; productType = "com.apple.product-type.application"; };\n  TL = {isa = XCConfigurationList; buildConfigurations = (TD /* Debug */, TR /* Release */, ); };\n  TD = {\n   isa = XCBuildConfiguration;\n   buildSettings = {\n    %s\n    INFOPLIST_FILE = App/Info.plist;\n    PRODUCT_BUNDLE_IDENTIFIER = com.x.app;\n   };\n   name = Debug;\n  };\n  TR = {\n   isa = XCBuildConfiguration;\n   %s\n   buildSettings = {\n    %s\n    INFOPLIST_FILE = App/Info.plist;\n    PRODUCT_BUNDLE_IDENTIFIER = com.x.app;\n   };\n   name = Release;\n  };\n };\n rootObject = P1;\n}\n' "$2" "${4:-}" "$3" > "$1/App.xcodeproj/project.pbxproj"
}
dl_check() {  # dl_check NAME DIR WANT, where WANT 1 means the finding fires
  local out; out="$(bash "$GUARD" "$2" 2>&1)"
  if grep -q 'BOTH-UNSAFE-DEEPLINK' <<<"$out"; then [ "$3" = 1 ] && ok "$1" || bad "$1"
  else [ "$3" = 0 ] && ok "$1" || bad "$1"; fi
  rm -rf "$2"
}
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = App/App.entitlements;'
dl_check "dl-1 an applinks domain in the Release entitlements counts as Universal Links" "$D" 0
D="$(dl_app)"; printf '<plist><dict><key>com.apple.developer.associated-domains</key><array><string>applinks:*.acme.example.io</string></array></dict></plist>' > "$D/App/App.entitlements"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = App/App.entitlements;'
dl_check "dl-2 a wildcard applinks domain counts as Universal Links" "$D" 0
D="$(dl_app)"; printf '<plist><dict><key>com.apple.developer.associated-domains</key><array><string>webcredentials:acme.example.io</string></array></dict></plist>' > "$D/App/App.entitlements"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = App/App.entitlements;'
dl_check "dl-3 a webcredentials only associated domain is still flagged" "$D" 1
D="$(dl_app)"
dl_check "dl-4 a URL scheme with no Universal Links is flagged" "$D" 1
D="$(dl_app)"; printf '<plist><dict><key>com.apple.developer.associated-domains</key><array><!-- <string>applinks:acme.example.io</string> --></array></dict></plist>' > "$D/App/App.entitlements"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = App/App.entitlements;'
dl_check "dl-comment an applinks entry inside an XML comment does not count" "$D" 1
D="$(dl_app)"; printf '<plist><dict><key>com.apple.developer.associated-domains</key><array><string>applinks:acme.example.io?mode=developer</string></array></dict></plist>' > "$D/App/App.entitlements"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = App/App.entitlements;'
dl_check "dl-dev a developer-mode applinks entry does not count" "$D" 1
D="$(dl_app)"; mkdir -p "$D/App.xcodeproj"
printf '<plist><dict/></plist>' > "$D/App/Release.entitlements"; printf '%s' "$DL_AL" > "$D/App/Development.entitlements"
printf '{\n R1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n CODE_SIGN_ENTITLEMENTS = App/Release.entitlements;\n INFOPLIST_FILE = App/Info.plist;\n IPHONEOS_DEPLOYMENT_TARGET = 16.0;\n PRODUCT_BUNDLE_IDENTIFIER = com.x.app;\n };\n name = Release;\n };\n}\n' > "$D/App.xcodeproj/project.pbxproj"
dl_check "dl-signing an entitlements file no release configuration signs with does not count" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"; printf '<plist><dict/></plist>' > "$D/App/Development.entitlements"
dl_pbx "$D" 'CODE_SIGN_ENTITLEMENTS = App/Development.entitlements;' '"CODE_SIGN_ENTITLEMENTS[sdk=iphoneos*]" = "$(PROJECT_DIR)/App/App.entitlements";'
dl_check "dl-vars an SDK-conditional key with PROJECT_DIR resolves to the signed file" "$D" 0
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/Entitlements.plist"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = "$(SRCROOT)/App/Entitlements.plist";'
dl_check "dl-plist a signed entitlements file named .plist counts" "$D" 0
D="$(dl_app)"; mkdir -p "$D/Config"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
printf '#include? "Missing.xcconfig"\n#include "Shared.xcconfig"\n' > "$D/Config/Release.xcconfig"
printf 'CODE_SIGN_ENTITLEMENTS = App/$(TARGET_NAME).entitlements // signed\n' > "$D/Config/Shared.xcconfig"
dl_pbx "$D" '' '' 'baseConfigurationReference = F1;'
dl_check "dl-xcconfig signing set through an included xcconfig counts" "$D" 0
D="$(dl_app)"; mkdir -p "$D/Config"; printf '<plist><dict/></plist>' > "$D/App/Release.entitlements"; printf '%s' "$DL_AL" > "$D/App/Staging.entitlements"
printf '#include "Shared.xcconfig"\n' > "$D/Config/Release.xcconfig"
printf 'CODE_SIGN_ENTITLEMENTS = $(SRCROOT)/App/Release.entitlements\n' > "$D/Config/Shared.xcconfig"
dl_pbx "$D" '' '' 'baseConfigurationReference = F1;'
dl_check "dl-xcconfig-unsigned an entitlements file the xcconfig does not sign does not count" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/Dev.entitlements"
dl_pbx "$D" 'CODE_SIGN_ENTITLEMENTS = App/Dev.entitlements;' ''
dl_check "dl-debug an entitlements file only the Debug configuration signs does not count" "$D" 1
D="$(dl_app)"; printf '<plist><dict/></plist>' > "$D/App/App.entitlements"; printf '%s' "$DL_AL" > "$D/App/Staging-Entitlements.plist"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = App/App.entitlements;'
dl_check "dl-plist-unsigned an unsigned .plist with applinks does not count" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/Entitlements.plist"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = $(MY_DIR)/App/Entitlements.plist;'
dl_check "dl-unresolved a signing path with an unknown variable counts nothing" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/Entitlements.plist"
dl_pbx "$D" '' '"CODE_SIGN_ENTITLEMENTS[sdk=iphonesimulator*]" = App/Entitlements.plist;'
dl_check "dl-simulator entitlements only the simulator SDK signs do not count" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
dl_check "dl-no-project without a project file the applinks entry counts nothing, as before" "$D" 1
# Several targets per project. dl_proj DIR PROJECT SPEC..., where SPEC is ID|NAME|PRODUCTTYPE|CFG^SETTINGS@CFG^SETTINGS.
dl_proj() {
  local dir="$1" proj="$2" objs="" tids="" pids="" pcfgs="" spec id name type cfgs one cname cids n=0; shift 2
  for spec in "$@"; do
    id="${spec%%|*}"; spec="${spec#*|}"; name="${spec%%|*}"; spec="${spec#*|}"; type="${spec%%|*}"; cfgs="${spec#*|}"; cids=""
    while [ -n "$cfgs" ]; do
      one="${cfgs%%@*}"; if [ "$one" = "$cfgs" ]; then cfgs=""; else cfgs="${cfgs#*@}"; fi
      n=$((n+1)); cname="${one%%^*}"
      objs="$objs  C$n = {isa = XCBuildConfiguration; buildSettings = {${one#*^} }; name = \"$cname\"; };\n"; cids="$cids C$n,"
      case " $pcfgs " in *" $cname "*) ;; *) pcfgs="$pcfgs $cname" ;; esac
    done
    objs="$objs  $id = {isa = PBXNativeTarget; buildConfigurationList = L$id; name = $name; productType = \"$type\"; };\n  L$id = {isa = XCConfigurationList; buildConfigurations = ($cids ); };\n"
    tids="$tids $id,"
  done
  for cname in $pcfgs; do n=$((n+1)); objs="$objs  C$n = {isa = XCBuildConfiguration; buildSettings = {SDKROOT = iphoneos; }; name = \"$cname\"; };\n"; pids="$pids C$n,"; done
  mkdir -p "$dir/$proj.xcodeproj"
  printf '{\n objects = {\n  PX = {isa = PBXProject; buildConfigurationList = PXL; targets = (%s ); };\n  PXL = {isa = XCConfigurationList; buildConfigurations = (%s ); };\n%b };\n rootObject = PX;\n}\n' "$tids" "$pids" "$objs" > "$dir/$proj.xcodeproj/project.pbxproj"
}
DL_APPTYPE='com.apple.product-type.application'
DL_NONE='<plist><dict/></plist>'
D="$(dl_app)"; printf '%s' "$DL_NONE" > "$D/App/Empty.entitlements"; mkdir -p "$D/Example/Example"
printf '<plist><dict/></plist>' > "$D/Example/Example/Info.plist"; printf '%s' "$DL_AL" > "$D/Example/Example/Example.entitlements"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = App/Empty.entitlements;'
dl_proj "$D/Example" Example "E1|Example|$DL_APPTYPE|Release^INFOPLIST_FILE = Example/Info.plist; CODE_SIGN_ENTITLEMENTS = Example/Example.entitlements;"
dl_check "dl-sibling applinks signed by an Example project never clear the app that owns the scheme" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_NONE" > "$D/App/Empty.entitlements"; printf '%s' "$DL_AL" > "$D/App/Mac.entitlements"
dl_proj "$D" App "T1|App|$DL_APPTYPE|Release^INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/Empty.entitlements;" \
  "T2|AppMac|$DL_APPTYPE|Release^SDKROOT = macosx; INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/Mac.entitlements;"
dl_check "dl-macos applinks on a macOS target that shares the plist do not cover iOS" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_NONE" > "$D/App/Empty.entitlements"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
dl_proj "$D" App "T1|App|$DL_APPTYPE|Release^INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/App.entitlements;" \
  "T2|AppMac|$DL_APPTYPE|Release^SDKROOT = macosx; INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/Empty.entitlements;"
dl_check "dl-macos-ios a macOS target sharing the plist is not an iOS build of it" "$D" 0
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
dl_proj "$D" App "T1|App|$DL_APPTYPE|Release^SDKROOT = auto; INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/App.entitlements;"
dl_check "dl-sdk-auto a target whose SDKROOT names no iOS platform counts nothing" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
dl_proj "$D" App "T1|App|$DL_APPTYPE|Release^SDKROOT = auto; SUPPORTED_PLATFORMS = \"iphoneos iphonesimulator\"; INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/App.entitlements;"
dl_check "dl-platforms SUPPORTED_PLATFORMS with iphoneos makes the target iOS" "$D" 0
D="$(dl_app)"; mkdir -p "$D/Config"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
printf 'CODE_SIGN_ENTITLEMENTS[sdk=iphoneos*] = App/App.entitlements\n' > "$D/Config/Release.xcconfig"
dl_pbx "$D" '' '' 'baseConfigurationReference = F1;'
dl_check "dl-xcconfig-sdk an SDK-conditional key inside an xcconfig resolves" "$D" 0
D="$(dl_app)"; mkdir -p "$D/Config"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"; printf '%s' "$DL_NONE" > "$D/App/Empty.entitlements"
printf 'CODE_SIGN_ENTITLEMENTS = App/App.entitlements\nCODE_SIGN_ENTITLEMENTS[sdk=iphoneos*] = App/Empty.entitlements\n' > "$D/Config/Release.xcconfig"
dl_pbx "$D" '' '' 'baseConfigurationReference = F1;'
dl_check "dl-xcconfig-device the device key in an xcconfig beats the plain key" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"; printf '%s' "$DL_NONE" > "$D/App/Empty.entitlements"
dl_pbx "$D" '' '"CODE_SIGN_ENTITLEMENTS[sdk=iphoneos*]" = App/Empty.entitlements; CODE_SIGN_ENTITLEMENTS = App/App.entitlements;'
dl_check "dl-device-wins the device key beats a plain key that names other entitlements" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"; printf '%s' "$DL_NONE" > "$D/App/Empty.entitlements"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = App/Empty.entitlements; "CODE_SIGN_ENTITLEMENTS[sdk=iphonesimulator*]" = App/App.entitlements;'
dl_check "dl-simulator-plain the plain key wins over a simulator key and the simulator file does not count" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
dl_pbx "$D" '' '"CODE_SIGN_ENTITLEMENTS[sdk=*]" = App/App.entitlements;'
dl_check "dl-sdk-star an any-SDK key counts as the plain key" "$D" 0
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/Acme.entitlements"
dl_pbx "$D" '' 'PRODUCT_NAME = Acme; CODE_SIGN_ENTITLEMENTS = "App/$(PRODUCT_NAME).entitlements";'
dl_check "dl-product-name PRODUCT_NAME from the build settings resolves" "$D" 0
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = "App/$(PRODUCT_NAME).entitlements";'
dl_check "dl-product-name-default PRODUCT_NAME defaults to the target name" "$D" 0
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/Release.entitlements"; printf '%s' "$DL_NONE" > "$D/App/Debug.entitlements"
dl_pbx "$D" 'CODE_SIGN_ENTITLEMENTS = "App/$(CONFIGURATION).entitlements";' 'CODE_SIGN_ENTITLEMENTS = "App/$(CONFIGURATION).entitlements";'
dl_check "dl-configuration CONFIGURATION resolves to the configuration being read" "$D" 0
D="$(dl_app)"; printf '%s' "$DL_NONE" > "$D/App/Release.entitlements"; printf '%s' "$DL_AL" > "$D/App/Debug.entitlements"
dl_pbx "$D" 'CODE_SIGN_ENTITLEMENTS = "App/$(CONFIGURATION).entitlements";' 'CODE_SIGN_ENTITLEMENTS = "App/$(CONFIGURATION).entitlements";'
dl_check "dl-configuration-debug CONFIGURATION never resolves to Debug for the Release build" "$D" 1
D="$(dl_app)"; mkdir -p "$D/Config"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
printf '#include "Shared.xcconfig" // shared settings\n' > "$D/Config/Release.xcconfig"
printf 'CODE_SIGN_ENTITLEMENTS = App/App.entitlements\n' > "$D/Config/Shared.xcconfig"
dl_pbx "$D" '' '' 'baseConfigurationReference = F1;'
dl_check "dl-include-comment an include with a trailing comment resolves" "$D" 0
D="$(dl_app)"; mkdir -p "$D/Config"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
printf '#include "../Pods/Target Support Files/Pods-App/Pods-App.release.xcconfig"\nCODE_SIGN_ENTITLEMENTS = App/App.entitlements\n' > "$D/Config/Release.xcconfig"
dl_pbx "$D" '' '' 'baseConfigurationReference = F1;'
dl_check "dl-include-pods a missing CocoaPods include sets nothing" "$D" 0
D="$(dl_app)"; mkdir -p "$D/Config"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
printf '#include "Missing.xcconfig"\nCODE_SIGN_ENTITLEMENTS = App/App.entitlements\n' > "$D/Config/Release.xcconfig"
dl_pbx "$D" '' '' 'baseConfigurationReference = F1;'
dl_check "dl-include-missing any other missing include counts nothing" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"; printf '%s' "$DL_NONE" > "$D/App/Empty.entitlements"
dl_proj "$D" App "T1|App|$DL_APPTYPE|Debug^INFOPLIST_FILE = App/Info.plist;@Release^INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/App.entitlements;@Release-AppStore^INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/Empty.entitlements;"
dl_check "dl-release-appstore every Release-like configuration must sign applinks" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"; printf '%s' "$DL_NONE" > "$D/App/Empty.entitlements"
dl_proj "$D" App "T1|App|$DL_APPTYPE|Production^INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/Empty.entitlements;@Staging^INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/App.entitlements;"
dl_check "dl-production a Production configuration counts as the Release build" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_NONE" > "$D/App/Empty.entitlements"; mkdir -p "$D/Widget"; printf '<plist><dict/></plist>' > "$D/Widget/Info.plist"; printf '%s' "$DL_AL" > "$D/Widget/Widget.entitlements"
dl_proj "$D" App "T1|App|$DL_APPTYPE|Release^INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/Empty.entitlements;" \
  "T2|Widget|com.apple.product-type.app-extension|Release^INFOPLIST_FILE = Widget/Info.plist; CODE_SIGN_ENTITLEMENTS = Widget/Widget.entitlements;"
dl_check "dl-extension applinks on a widget extension never cover the app" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"; printf '<plist><dict/></plist>' > "$D/App/Host.plist"
dl_proj "$D" App "T1|App|$DL_APPTYPE|Release^INFOPLIST_FILE = App/Host.plist;" \
  "T2|AppUnit|com.apple.product-type.bundle.unit-test|Release^INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/App.entitlements;"
dl_check "dl-test-target a test bundle that owns the scheme plist never clears it" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
printf '<plist><dict><key>CFBundleURLSchemes</key><array><string>acme</string></array></dict></plist>' > "$D/App/Extra.plist"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = App/App.entitlements;'
dl_check "dl-unowned a scheme plist no app target owns keeps the finding" "$D" 1
D="$(dl_app)"; printf '<plist><dict><key>com.apple.developer.associated-domains</key><array><string>webcredentials:acme.example.io</string></array><key>com.example.notes</key><array><string>applinks:acme.example.io</string></array></dict></plist>' > "$D/App/App.entitlements"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = App/App.entitlements;'
dl_check "dl-other-key applinks under another entitlement key do not count" "$D" 1
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"; printf '%s' "$DL_NONE" > "$D/App/Empty.entitlements"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = App/Empty.entitlements; "CODE_SIGN_ENTITLEMENTS[sdk=iphoneos*]" = App/App.entitlements;'
dl_check "dl-device-over-plain the device key that names applinks beats a plain key without them" "$D" 0
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"; printf '%s' "$DL_NONE" > "$D/App/Empty.entitlements"
dl_proj "$D" App "T1|App|$DL_APPTYPE|Production^INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/App.entitlements;@Staging^INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/Empty.entitlements;"
dl_check "dl-production-only with a Production configuration a Staging one is not the Release build" "$D" 0
D="$(dl_app)"; mkdir -p "$D/Config"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"; printf '%s' "$DL_NONE" > "$D/App/Empty.entitlements"
printf 'CODE_SIGN_ENTITLEMENTS = App/Empty.entitlements\nCODE_SIGN_ENTITLEMENTS[config=Release] = App/App.entitlements\n' > "$D/Config/Release.xcconfig"
dl_pbx "$D" '' '' 'baseConfigurationReference = F1;'
dl_check "dl-config-release a config condition naming Release applies to the Release build" "$D" 0
D="$(dl_app)"; mkdir -p "$D/Config"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"; printf '%s' "$DL_NONE" > "$D/App/Empty.entitlements"
printf 'CODE_SIGN_ENTITLEMENTS = App/Empty.entitlements\nCODE_SIGN_ENTITLEMENTS[config=Debug] = App/App.entitlements\n' > "$D/Config/Release.xcconfig"
dl_pbx "$D" '' '' 'baseConfigurationReference = F1;'
dl_check "dl-config-debug a config condition naming Debug never applies to the Release build" "$D" 1
# Only a plist, Expo app.json or app.config, or a build setting declares a scheme. A source comment does not.
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
printf '// Read CFBundleURLSchemes from the bundle\nlet ready = true\n' > "$D/App/Links.swift"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = App/App.entitlements;'
dl_check "dl-swift-comment a Swift comment naming CFBundleURLSchemes never blocks the clearing" "$D" 0
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
printf '{"expo":{"ios":{"infoPlist":{"CFBundleURLTypes":[{"CFBundleURLSchemes":["acme"]}]}}}}' > "$D/app.json"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = App/App.entitlements;'
dl_check "dl-expo a scheme in Expo app.json that no target owns keeps the finding" "$D" 1
D="$(mk_ios_clean)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
dl_proj "$D" App "T1|App|$DL_APPTYPE|Release^INFOPLIST_KEY_CFBundleURLTypes = CFBundleURLSchemes; INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/App.entitlements;"
dl_check "dl-settings a scheme in build settings clears with Release applinks" "$D" 0
D="$(mk_ios_clean)"; printf '%s' "$DL_NONE" > "$D/App/App.entitlements"
dl_proj "$D" App "T1|App|$DL_APPTYPE|Release^INFOPLIST_KEY_CFBundleURLTypes = CFBundleURLSchemes; INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/App.entitlements;"
dl_check "dl-settings-none a scheme in build settings without Release applinks is flagged" "$D" 1
# INFOPLIST_FILE resolves per configuration. A plist only a Debug configuration owns never blocks.
D="$(mk_ios_clean)"; printf '%s' "$DL_SCHEME" > "$D/App/Info-Debug.plist"; printf '%s' "$DL_SCHEME" > "$D/App/Info-Release.plist"
printf '%s' "$DL_AL" > "$D/App/App.entitlements"
dl_proj "$D" App "T1|App|$DL_APPTYPE|Debug^INFOPLIST_FILE = \"App/Info-\$(CONFIGURATION).plist\";@Release^INFOPLIST_FILE = \"App/Info-\$(CONFIGURATION).plist\"; CODE_SIGN_ENTITLEMENTS = App/App.entitlements;"
dl_check "dl-plist-debug a scheme plist only Debug owns never blocks the clearing" "$D" 0
# Build-setting modifiers resolve when the base value is known.
for m in identifier rfc1034identifier c99extidentifier lower upper; do
  case "$m" in identifier|c99extidentifier) f="My_App" ;; rfc1034identifier) f="My-App" ;; lower) f="my app" ;; upper) f="MY APP" ;; esac
  D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/$f.entitlements"
  dl_pbx "$D" '' "PRODUCT_NAME = \"My App\"; CODE_SIGN_ENTITLEMENTS = \"App/\$(PRODUCT_NAME:$m).entitlements\";"
  dl_check "dl-mod-$m PRODUCT_NAME:$m resolves" "$D" 0
done
# SDKROOT auto is iOS when an iOS deployment target is set.
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"
dl_proj "$D" App "T1|App|$DL_APPTYPE|Release^SDKROOT = auto; IPHONEOS_DEPLOYMENT_TARGET = 16.0; INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/App.entitlements;"
dl_check "dl-sdk-auto-ios SDKROOT auto with an iOS deployment target is iOS" "$D" 0
D="$(dl_app)"; printf '%s' "$DL_AL" > "$D/App/App.entitlements"; printf '%s' "$DL_NONE" > "$D/App/Empty.entitlements"
dl_proj "$D" App "T1|App|$DL_APPTYPE|Release^INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/App.entitlements;" \
  "T2|AppMac|$DL_APPTYPE|Release^SDKROOT = auto; SUPPORTED_PLATFORMS = macosx; IPHONEOS_DEPLOYMENT_TARGET = 16.0; INFOPLIST_FILE = App/Info.plist; CODE_SIGN_ENTITLEMENTS = App/Empty.entitlements;"
dl_check "dl-sdk-auto-mac SDKROOT auto with only macOS platforms is not iOS" "$D" 0
# Apple documents mode=managed as reaching only devices under an MDM profile.
D="$(dl_app)"; printf '<plist><dict><key>com.apple.developer.associated-domains</key><array><string>applinks:acme.example.io?mode=managed</string></array></dict></plist>' > "$D/App/App.entitlements"
dl_pbx "$D" '' 'CODE_SIGN_ENTITLEMENTS = App/App.entitlements;'
dl_check "dl-managed a managed-mode applinks entry does not count" "$D" 1

# ===== Issue #612. Review findings, pinned =====
# The project root is itself an Expo app and a nested Expo app lives under it. The child must not vouch for the root.
mk_root_app_plus_child() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/App" "$d/apps/child/ios/Child"
  printf '{"expo":{"name":"root"}}' > "$d/app.json"
  printf '<plist><dict></dict></plist>' > "$d/ios/App/Info.plist"
  printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$d/ios/App/A.swift"
  printf '{"expo":{"name":"child"}}' > "$d/apps/child/app.json"
  printf '<plist><dict><key>NSLocationWhenInUseUsageDescription</key><string>Show stores</string><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$d/apps/child/ios/Child/Info.plist"
  printf '%s' "$PLIST_EMPTY" > "$d/apps/child/ios/Child/PrivacyInfo.xcprivacy"
  printf 'let policy="https://child.example.io/privacy-policy"\n' > "$d/apps/child/ios/Child/C.swift"
  echo "$d"
}
# A native app at the root with a demo Xcode project nested under Examples. The demo is part of the repo, not a second app.
mk_root_xcode_plus_demo() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/App.xcodeproj/project.xcworkspace" "$d/App" "$d/Examples/Demo.xcodeproj" "$d/Examples/Demo"
  printf 'X=1;\n' > "$d/App.xcodeproj/project.pbxproj"
  printf '<plist><dict></dict></plist>' > "$d/App/Info.plist"
  printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$d/App/A.swift"
  printf 'X=1;\n' > "$d/Examples/Demo.xcodeproj/project.pbxproj"
  printf 'let demo = 1\n' > "$d/Examples/Demo/D.swift"
  echo "$d"
}
# A stray Pods tree under a root ios folder must not make the root an app and re-pool two real apps.
mk_pods_at_root() {
  local d; d="$(mk_pooled_mono)"; mkdir -p "$d/ios/Pods/Foo.xcodeproj"
  printf 'X=1;\n' > "$d/ios/Pods/Foo.xcodeproj/project.pbxproj"
  echo "$d"
}
# A Heroku-style app.json in a tooling folder is not an app. One real app means the plain report.
mk_heroku_json_sibling() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/apps/mobile/ios/App" "$d/tools/cli"
  printf '{"expo":{"name":"mobile"}}' > "$d/apps/mobile/app.json"
  printf '<plist><dict></dict></plist>' > "$d/apps/mobile/ios/App/Info.plist"
  printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$d/apps/mobile/ios/App/A.swift"
  printf '{"name":"cli","description":"a deploy manifest","stack":"heroku-22"}' > "$d/tools/cli/app.json"
  printf 'console.log(1)\n' > "$d/tools/cli/index.js"
  echo "$d"
}
# A Flutter package (pubspec, no platform folder) next to a Flutter app is a library. One app means the plain report.
mk_flutter_pkg_sibling() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/apps/mobile/ios/Runner" "$d/apps/mobile/lib" "$d/packages/ui/lib"
  printf 'name: mobile\ndependencies:\n  permission_handler: ^11.0.0\n' > "$d/apps/mobile/pubspec.yaml"
  printf "import 'package:permission_handler/permission_handler.dart';\nvoid main(){Permission.camera.request();}\n" > "$d/apps/mobile/lib/main.dart"
  printf '<plist><dict></dict></plist>' > "$d/apps/mobile/ios/Runner/Info.plist"
  printf 'name: ui\n' > "$d/packages/ui/pubspec.yaml"
  printf 'class Ui {}\n' > "$d/packages/ui/lib/ui.dart"
  echo "$d"
}
# Two bare native projects under the conventional names, nothing at the root. Each is its own app.
mk_bare_ios_android() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/App.xcodeproj" "$d/ios/App" "$d/android/app/src/main"
  printf 'X=1;\n' > "$d/ios/App.xcodeproj/project.pbxproj"
  printf '<plist><dict></dict></plist>' > "$d/ios/App/Info.plist"
  printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$d/ios/App/A.swift"
  printf "include ':app'\n" > "$d/android/settings.gradle"
  printf '<manifest><uses-permission android:name="android.permission.ACCESS_BACKGROUND_LOCATION"/></manifest>' > "$d/android/app/src/main/AndroidManifest.xml"
  echo "$d"
}

# 125 a nested clean app never vouches for the root app, and the root scan leaves the nested app out
D="$(mk_root_app_plus_child)"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
ROOT_SECTION="$(echo "$OUT" | awk -v r="App. $D" '$0==r{p=1;next} /^App\. /{p=0} p')"
CHILD_SECTION="$(echo "$OUT" | awk '/^App\. .*\/apps\/child$/{p=1;next} /^App\. |^Summary\.|^== Regulatory/{p=0} p')"
[ "$RC" -eq 2 ] && [ "$(grep -c '^App\. ' <<<"$OUT")" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ROOT_SECTION" && ! grep -q '\[CRITICAL\]' <<<"$CHILD_SECTION" && ok "612-13 root app plus nested app are scanned apart" || bad "612-13 root app plus nested app are scanned apart (rc=$RC)"
rm -rf "$D"

# 126 a demo Xcode project nested under a root native app stays part of that app. documented, pinned
D="$(mk_root_xcode_plus_demo)"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^Project\. $D$" <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "612-14 a nested demo Xcode project never splits a root native app" || bad "612-14 a nested demo Xcode project never splits a root native app (rc=$RC)"
rm -rf "$D"

# 127 a Pods tree under a root ios folder cannot make the root an app
D="$(mk_pods_at_root)"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$(grep -c '^App\. ' <<<"$OUT")" -eq 2 ] && [ "$RC" -eq 2 ] && ok "612-15 Pods under a root ios folder never re-pool the apps" || bad "612-15 Pods under a root ios folder never re-pool the apps (rc=$RC sections=$(grep -c '^App\. ' <<<"$OUT"))"
rm -rf "$D"

# 128 an app.json that is not Expo or React Native is not an app
D="$(mk_heroku_json_sibling)"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^Project\. $D$" <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "612-16 a Heroku app.json never becomes an app section" || bad "612-16 a Heroku app.json never becomes an app section (rc=$RC)"
rm -rf "$D"

# 129 a Flutter package without a platform folder is a library, not an app
D="$(mk_flutter_pkg_sibling)"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^Project\. $D$" <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && ok "612-17 a Flutter package never becomes an app section" || bad "612-17 a Flutter package never becomes an app section (rc=$RC)"
rm -rf "$D"

# 130 two bare native projects under ios/ and android/ with nothing at the root are two apps
D="$(mk_bare_ios_android)"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$(grep -c '^App\. ' <<<"$OUT")" -eq 2 ] && grep -q 'GOOGLE-PERM-BACKGROUND-LOCATION' <<<"$OUT" && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "612-18 bare ios and android projects side by side are two apps" || bad "612-18 bare ios and android projects side by side are two apps (rc=$RC)"
rm -rf "$D"

# 131 the deadline section cannot be skipped from the environment
D="$(mk_ios_clean)"
OUT="$(DEADLINE_DONE=1 bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q 'Regulatory Compliance Deadline Status' <<<"$OUT" && ok "612-19 DEADLINE_DONE from the environment is ignored" || bad "612-19 DEADLINE_DONE from the environment is ignored (rc=$RC)"
rm -rf "$D"

# 132 a project path with a space still splits into its apps
B="$(mktemp -d)"; D="$B/my app"; mkdir -p "$D"; SRC="$(mk_pooled_mono)"; cp -R "$SRC"/. "$D"/; rm -rf "$SRC"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$(grep -c '^App\. ' <<<"$OUT")" -eq 2 ] && [ "$RC" -eq 2 ] && ok "612-20 a path with a space still splits into apps" || bad "612-20 a path with a space still splits into apps (rc=$RC)"
rm -rf "$B"

# 133 a truncated blob falls back to the per-file scan instead of passing silently
D="$(mk_ios_bad)"
OUT="$( ( ulimit -f 1; bash "$GUARD" "$D" 2>&1 ) )"; RC=$?
grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "612-21 a blob that cannot be written falls back and still blocks" || bad "612-21 a blob that cannot be written falls back and still blocks (rc=$RC)"
rm -rf "$D"

# 134 a multi-app scan leaves no temp files behind
D="$(mk_pooled_mono)"; T="$(mktemp -d)"
TMPDIR="$T" bash "$GUARD" "$D" >/dev/null 2>&1
[ -z "$(ls -A "$T")" ] && ok "612-22 a multi-app scan leaves no temp files" || bad "612-22 a multi-app scan leaves no temp files ($(ls -A "$T" | wc -l | tr -d ' ') left)"
rm -rf "$D" "$T"

# 135 a workspace inside an Xcode project bundle never becomes an app of its own
D="$(mk_ios_precision_safe)"; mkdir -p "$D/App.xcodeproj/project.xcworkspace"; printf '<Workspace/>' > "$D/App.xcodeproj/project.xcworkspace/contents.xcworkspacedata"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^Project\. $D$" <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && [ "$RC" -eq 0 ] && ok "612-23 a workspace inside the project bundle never splits the app" || bad "612-23 a workspace inside the project bundle never splits the app (rc=$RC)"
rm -rf "$D"

# ===== Issue #612. Pinned =====
# 136 a trailing slash on the project path still keeps the nested app out of the root scan
D="$(mk_root_app_plus_child)"
OUT="$(bash "$GUARD" "$D/" 2>&1)"; RC=$?
ROOT_SECTION="$(echo "$OUT" | awk -v r="App. $D/" '$0==r{p=1;next} /^App\. /{p=0} p')"
[ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ROOT_SECTION" && ok "612-24 a trailing slash on the project path changes nothing" || bad "612-24 a trailing slash on the project path changes nothing (rc=$RC)"
rm -rf "$D"

# 137 a nested app's privacy manifest never vouches for the root app
D="$(mk_root_app_plus_child)"
printf 'let d = UserDefaults.standard\n' > "$D/ios/App/B.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
ROOT_SECTION="$(echo "$OUT" | awk -v r="App. $D" '$0==r{p=1;next} /^App\. /{p=0} p')"
grep -q 'APPLE-PRIVACY-MANIFEST-MISSING' <<<"$ROOT_SECTION" && ok "612-25 a nested app's privacy manifest never vouches for the root" || bad "612-25 a nested app's privacy manifest never vouches for the root (rc=$RC)"
rm -rf "$D"

# 138 a nested app's release minification never vouches for the root Android app
D="$(mktemp -d)"; mkdir -p "$D/android/app/src/main" "$D/apps/child/android/app/src/main"
printf '{"expo":{"name":"root"}}' > "$D/app.json"
printf "include ':app'\n" > "$D/android/settings.gradle"
printf 'android { buildTypes { release { minifyEnabled false } } }\n' > "$D/android/app/build.gradle"
printf '<manifest xmlns:android="http://schemas.android.com/apk/res/android"></manifest>' > "$D/android/app/src/main/AndroidManifest.xml"
printf '{"expo":{"name":"child"}}' > "$D/apps/child/app.json"
printf "include ':app'\n" > "$D/apps/child/android/settings.gradle"
printf 'android { buildTypes { release { minifyEnabled true } } }\n' > "$D/apps/child/android/app/build.gradle"
printf '<manifest xmlns:android="http://schemas.android.com/apk/res/android"></manifest>' > "$D/apps/child/android/app/src/main/AndroidManifest.xml"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
ROOT_SECTION="$(echo "$OUT" | awk -v r="App. $D" '$0==r{p=1;next} /^App\. /{p=0} p')"
grep -q 'ANDROID-R8-OPTIMIZATION-MISSING' <<<"$ROOT_SECTION" && ok "612-26 a nested app's minification never vouches for the root" || bad "612-26 a nested app's minification never vouches for the root (rc=$RC)"
rm -rf "$D"

# 139 a Flutter plugin has platform folders and is still a library
D="$(mktemp -d)"; mkdir -p "$D/apps/mobile/ios/App" "$D/packages/camera_plugin/ios/Classes"
printf '{"expo":{"name":"mobile"}}' > "$D/apps/mobile/app.json"
printf '<plist><dict></dict></plist>' > "$D/apps/mobile/ios/App/Info.plist"
printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$D/apps/mobile/ios/App/A.swift"
printf 'name: camera_plugin\nflutter:\n  plugin:\n    platforms:\n      ios:\n        pluginClass: CameraPlugin\n' > "$D/packages/camera_plugin/pubspec.yaml"
printf 'final class CameraPlugin {}\n' > "$D/packages/camera_plugin/ios/Classes/CameraPlugin.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^Project\. $D$" <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "612-27 a Flutter plugin never becomes an app section" || bad "612-27 a Flutter plugin never becomes an app section (rc=$RC)"
rm -rf "$D"

# 140 a source file that ends with the old static marker text cannot forge a complete blob
D="$(mktemp -d)"; mkdir -p "$D/App"
printf '<plist><dict></dict></plist>' > "$D/App/Info.plist"
printf '%*s%s' 494 '' '~~ascg~blob~end~~' > "$D/App/a.swift"
printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$D/App/z.swift"
OUT="$( ( ulimit -f 1; bash "$GUARD" "$D" 2>&1 ) )"; RC=$?
grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "612-28 a forged end marker never certifies a truncated blob" || bad "612-28 a forged end marker never certifies a truncated blob (rc=$RC)"
rm -rf "$D"

# 141 an app eleven levels down is still detected, and the tree is scanned in one piece
D="$(mktemp -d)"; P="$D/a/b/c/d/e/f/g/h/i/ios"; mkdir -p "$P/Acme.xcodeproj" "$P/Acme"
printf 'X=1;\n' > "$P/Acme.xcodeproj/project.pbxproj"
printf '<plist><dict></dict></plist>' > "$P/Acme/Info.plist"
printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$P/Acme/A.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q 'Platforms\. iOS=1' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "612-29 an app eleven levels down is detected" || bad "612-29 an app eleven levels down is detected (rc=$RC)"
rm -rf "$D"

# 142 an Android app with no Gradle file at all still gets the R8 finding, as it always did
D="$(mktemp -d)"; mkdir -p "$D/android/app/src/main"
printf '<manifest xmlns:android="http://schemas.android.com/apk/res/android"></manifest>' > "$D/android/app/src/main/AndroidManifest.xml"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q 'ANDROID-R8-OPTIMIZATION-MISSING' <<<"$OUT" && ok "612-30 no Gradle file still means the R8 finding" || bad "612-30 no Gradle file still means the R8 finding (rc=$RC)"
rm -rf "$D"

# ===== Issue #612. Pinned =====
# 143 a nested app whose name carries glob characters is still kept out of the root scan
D="$(mktemp -d)"; mkdir -p "$D/ios/App" "$D/apps/[child]/ios/Child"
printf '{"expo":{"name":"root"}}' > "$D/app.json"
printf '<plist><dict></dict></plist>' > "$D/ios/App/Info.plist"
printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$D/ios/App/A.swift"
printf '{"expo":{"name":"child"}}' > "$D/apps/[child]/app.json"
printf '<plist><dict><key>NSLocationWhenInUseUsageDescription</key><string>Stores</string></dict></plist>' > "$D/apps/[child]/ios/Child/Info.plist"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
ROOT_SECTION="$(echo "$OUT" | awk -v r="App. $D" '$0==r{p=1;next} /^App\. /{p=0} p')"
grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ROOT_SECTION" && [ "$RC" -eq 2 ] && ok "612-31 a nested app named with brackets is still pruned from the root scan" || bad "612-31 a nested app named with brackets is still pruned from the root scan (rc=$RC)"
rm -rf "$D"

# 144 a Flutter plugin with an android folder under a root app is part of the repo, never a second app
D="$(mktemp -d)"; mkdir -p "$D/ios/App" "$D/packages/plugin/android/src/main"
printf '{"expo":{"name":"root"}}' > "$D/app.json"
printf '<plist><dict></dict></plist>' > "$D/ios/App/Info.plist"
printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$D/ios/App/A.swift"
printf 'name: plugin\nflutter:\n  plugin:\n    platforms:\n      android:\n        package: com.example.plugin\n' > "$D/packages/plugin/pubspec.yaml"
printf '<manifest xmlns:android="http://schemas.android.com/apk/res/android"></manifest>' > "$D/packages/plugin/android/src/main/AndroidManifest.xml"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^Project\. $D$" <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "612-32 a Flutter plugin's android folder never becomes an app" || bad "612-32 a Flutter plugin's android folder never becomes an app (rc=$RC)"
rm -rf "$D"

# 145 two Android app modules with no settings file are two apps, and the clean one never vouches
D="$(mktemp -d)"; mkdir -p "$D/apps/a/app/src/main" "$D/apps/b/app/src/main"
printf "plugins { id 'com.android.application' }\nandroid { buildTypes { release { minifyEnabled false } } }\n" > "$D/apps/a/app/build.gradle"
printf "plugins { id 'com.android.application' }\nandroid { buildTypes { release { minifyEnabled true } } }\n" > "$D/apps/b/app/build.gradle"
printf '<manifest xmlns:android="http://schemas.android.com/apk/res/android"></manifest>' > "$D/apps/a/app/src/main/AndroidManifest.xml"
printf '<manifest xmlns:android="http://schemas.android.com/apk/res/android"></manifest>' > "$D/apps/b/app/src/main/AndroidManifest.xml"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
A_SECTION="$(echo "$OUT" | awk '/^App\. .*\/apps\/a\/app$/{p=1;next} /^App\. |^Summary\.|^== Regulatory/{p=0} p')"
[ "$(grep -c '^App\. ' <<<"$OUT")" -eq 2 ] && grep -q 'ANDROID-R8-OPTIMIZATION-MISSING' <<<"$A_SECTION" && ok "612-33 Android app modules without a settings file are two apps" || bad "612-33 Android app modules without a settings file are two apps (rc=$RC sections=$(grep -c '^App\. ' <<<"$OUT"))"
rm -rf "$D"

# 146 a React Native native module (peerDependencies, an android folder, no app config) next to one app is a library
D="$(mktemp -d)"; mkdir -p "$D/apps/mobile/ios/App" "$D/packages/rn-lib/android/src/main"
printf '{"expo":{"name":"mobile"}}' > "$D/apps/mobile/app.json"
printf '<plist><dict></dict></plist>' > "$D/apps/mobile/ios/App/Info.plist"
printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$D/apps/mobile/ios/App/A.swift"
printf '{"name":"rn-lib","peerDependencies":{"react-native":"*"}}' > "$D/packages/rn-lib/package.json"
printf "plugins { id 'com.android.library' }\nandroid { }\n" > "$D/packages/rn-lib/android/build.gradle"
printf '<manifest xmlns:android="http://schemas.android.com/apk/res/android"></manifest>' > "$D/packages/rn-lib/android/src/main/AndroidManifest.xml"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^Project\. $D$" <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "612-34 a React Native module never becomes an app section" || bad "612-34 a React Native module never becomes an app section (rc=$RC)"
rm -rf "$D"

# ===== Issue #612. Hook-contract persona findings, pinned =====
# 147 a manifest inside a test fixture directory never becomes an app root
D="$(mk_ios_bad)"; mkdir -p "$D/__tests__/fixtures/android/app/src/main"
printf '<manifest><uses-permission android:name="android.permission.ACCESS_BACKGROUND_LOCATION"/></manifest>' > "$D/__tests__/fixtures/android/app/src/main/AndroidManifest.xml"
printf "plugins { id 'com.android.application' }\n" > "$D/__tests__/fixtures/android/app/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^Project\. $D$" <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && ! grep -q 'BACKGROUND-LOCATION' <<<"$OUT" && ok "612-35 a test fixture never becomes an app root" || bad "612-35 a test fixture never becomes an app root (rc=$RC)"
rm -rf "$D"

# 148 a project path that is a symlink is scanned through its target instead of passing silently
REAL="$(mk_ios_bad)"; LINK="$(mktemp -d)/link"; ln -s "$REAL" "$LINK"
OUT="$(bash "$GUARD" "$LINK" 2>&1)"; RC=$?
grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "612-36 a symlinked project path is scanned" || bad "612-36 a symlinked project path is scanned (rc=$RC)"
rm -rf "$REAL" "$(dirname "$LINK")"

# 149 an app whose package.json carries a peer dependency is still an app when it owns its platform projects
D="$(mktemp -d)"; mkdir -p "$D/apps/peer/ios/App.xcodeproj" "$D/apps/peer/ios/App" "$D/apps/peer/android/app/src/main" "$D/apps/other/ios/Other"
printf '{"dependencies":{"react-native":"0.75.0"},"peerDependencies":{"react":"18.0.0"}}' > "$D/apps/peer/package.json"
printf 'X=1;\n' > "$D/apps/peer/ios/App.xcodeproj/project.pbxproj"
printf '<plist><dict></dict></plist>' > "$D/apps/peer/ios/App/Info.plist"
printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$D/apps/peer/ios/App/A.swift"
printf "include ':app'\n" > "$D/apps/peer/android/settings.gradle"
printf '<manifest xmlns:android="http://schemas.android.com/apk/res/android"></manifest>' > "$D/apps/peer/android/app/src/main/AndroidManifest.xml"
printf '{"expo":{"name":"other"}}' > "$D/apps/other/app.json"
printf '<plist><dict></dict></plist>' > "$D/apps/other/ios/Other/Info.plist"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$(grep -c '^App\. ' <<<"$OUT")" -eq 2 ] && [ "$RC" -eq 2 ] && ok "612-37 an app with a peer dependency and its own platform projects is an app" || bad "612-37 an app with a peer dependency and its own platform projects is an app (rc=$RC sections=$(grep -c '^App\. ' <<<"$OUT"))"
rm -rf "$D"

# ===== Issues #655, #656, #657. App root detection edges left open by #614 =====
# An Expo app next to a workspace member that is a React Native app by package.json alone. $1 is the member's native folder.
mk_rn_pkg_member() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/apps/a/ios/App" "$d/apps/b/src"
  printf '{"expo":{"name":"a"}}' > "$d/apps/a/app.json"
  printf '<plist><dict></dict></plist>' > "$d/apps/a/ios/App/Info.plist"
  printf '{"name":"b","dependencies":{"react":"18.3.1","%s":"0.75.0"}}' "$2" > "$d/apps/b/package.json"
  printf 'export default function B() {}\n' > "$d/apps/b/src/App.tsx"
  case "$1" in
    ios) mkdir -p "$d/apps/b/ios/B"; printf "platform :ios, '15.0'\n" > "$d/apps/b/ios/Podfile"; printf 'import UIKit\n' > "$d/apps/b/ios/B/AppDelegate.swift" ;;
    android) mkdir -p "$d/apps/b/android/app/src/main/java"; printf 'org.gradle.jvmargs=-Xmx2g\n' > "$d/apps/b/android/gradle.properties" ;;
  esac
  echo "$d"
}
# 655 a React Native or Expo app with no app.json or app.config is an app when package.json depends on it and it owns a native folder
D="$(mk_rn_pkg_member ios react-native)"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$(grep -c '^App\. ' <<<"$OUT")" -eq 2 ] && grep -q "^App\. $D/apps/b$" <<<"$OUT" && ok "655-1 a React Native workspace member with an ios folder is its own app" || bad "655-1 a React Native workspace member with an ios folder is its own app (rc=$RC sections=$(grep -c '^App\. ' <<<"$OUT"))"
rm -rf "$D"
D="$(mk_rn_pkg_member android expo)"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$(grep -c '^App\. ' <<<"$OUT")" -eq 2 ] && grep -q "^App\. $D/apps/b$" <<<"$OUT" && ok "655-2 an Expo workspace member with only an android folder is its own app" || bad "655-2 an Expo workspace member with only an android folder is its own app (rc=$RC sections=$(grep -c '^App\. ' <<<"$OUT"))"
rm -rf "$D"
# a native-module library. peerDependencies, react-native only as a dev dependency, ios and android source folders
D="$(mk_rn_pkg_member none react)"; rm -rf "$D/apps/b"; mkdir -p "$D/packages/rn-lib/ios" "$D/packages/rn-lib/android/src/main/java"
printf '{"name":"rn-lib","peerDependencies":{"react-native":"*"},"devDependencies":{"react-native":"0.75.0"}}' > "$D/packages/rn-lib/package.json"
printf '#import <React/RCTBridgeModule.h>\n' > "$D/packages/rn-lib/ios/RNLib.m"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^Project\. $D$" <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && ok "655-3 a native-module library with peerDependencies is still not an app" || bad "655-3 a native-module library with peerDependencies is still not an app (rc=$RC)"
# react-native only as a dev dependency, no peerDependencies, an ios folder. a tooling package, not an app
rm -rf "$D/packages/rn-lib"; mkdir -p "$D/tools/e2e/ios"
printf '{"name":"e2e","devDependencies":{"react-native":"0.75.0","detox":"20.0.0"}}' > "$D/tools/e2e/package.json"
printf 'describe("x", () => {})\n' > "$D/tools/e2e/ios/flow.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^Project\. $D$" <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && ok "655-4 react-native as a dev dependency only never makes an app" || bad "655-4 react-native as a dev dependency only never makes an app (rc=$RC)"
rm -rf "$D"

# 656 a bare Xcode project in an examples folder under a root Expo app stays part of the root scan
D="$(mktemp -d)"; mkdir -p "$D/ios/App" "$D/examples/NativeDemo/Demo.xcodeproj" "$D/examples/NativeDemo/Demo"
printf '{"expo":{"name":"root"}}' > "$D/app.json"
printf '<plist><dict></dict></plist>' > "$D/ios/App/Info.plist"
printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$D/ios/App/A.swift"
printf 'X=1;\n' > "$D/examples/NativeDemo/Demo.xcodeproj/project.pbxproj"
printf '<plist><dict></dict></plist>' > "$D/examples/NativeDemo/Demo/Info.plist"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^Project\. $D$" <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "656-1 a nested demo Xcode project never splits a root framework app" || { bad "656-1 a nested demo Xcode project never splits a root framework app (rc=$RC)"; grep -E '^(Project|Apps?)\. ' <<<"$OUT" | head -5 | sed 's/^/    | /'; }
rm -rf "$D"

# 657 an app directory linked into the tree from outside it is followed one level and scanned
mk_linked_app() {  # prints the project dir. the linked app lives in a sibling temp dir, removed with rm_linked
  local d ext; d="$(mktemp -d)"; ext="$(mk_ios_bad)"; mkdir -p "$d/apps"
  printf 'X=1;\n' > "$ext/App/project.pbxproj"; mkdir -p "$ext/App.xcodeproj"; mv "$ext/App/project.pbxproj" "$ext/App.xcodeproj/"
  ln -s "$ext" "$d/apps/linked"
  echo "$d"
}
rm_linked() { rm -rf "$(cd "$1/apps/linked" 2>/dev/null && pwd -P)" "$1"; }
D="$(mk_linked_app)"; mkdir -p "$D/apps/a/ios/App"
printf '{"expo":{"name":"a"}}' > "$D/apps/a/app.json"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/apps/a/ios/App/Info.plist"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
LINK_SECTION="$(echo "$OUT" | awk '/^App\. .*\/apps\/linked$/{p=1;next} /^App\. |^Summary\.|^== Regulatory/{p=0} p')"
[ "$(grep -c '^App\. ' <<<"$OUT")" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$LINK_SECTION" && [ "$RC" -eq 2 ] && ok "657-1 a linked app beside a real app is scanned on its own" || bad "657-1 a linked app beside a real app is scanned on its own (rc=$RC sections=$(grep -c '^App\. ' <<<"$OUT"))"
rm_linked "$D"
D="$(mk_linked_app)"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^App\. $D/apps/linked$" <<<"$OUT" && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "657-2 a linked app that is the only app is still scanned" || bad "657-2 a linked app that is the only app is still scanned (rc=$RC)"
rm_linked "$D"
# a clean linked app must never replace the scan of the project's own unmarked source 
D="$(mk_ios_bad)"; EXT="$(mk_ios_clean)"; mkdir -p "$EXT/App.xcodeproj" "$D/apps"; printf 'X=1;\n' > "$EXT/App.xcodeproj/project.pbxproj"
ln -s "$EXT" "$D/apps/linked"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^App\. $D/apps/linked$" <<<"$OUT" && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "657-4 a clean linked app does not hide the project's own critical findings" || bad "657-4 a clean linked app does not hide the project's own critical findings (rc=$RC)"
rm -rf "$D" "$EXT"
D="$(mktemp -d)"; EXT="$(mk_ios_clean)"; mkdir -p "$EXT/App.xcodeproj" "$D/apps"; printf 'X=1;\n' > "$EXT/App.xcodeproj/project.pbxproj"
ln -s "$EXT" "$D/apps/linked"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q '^CLEAR\.' <<<"$OUT" && ! grep -q 'NOT CHECKED' <<<"$OUT" && [ "$RC" -eq 0 ] && ok "657-5 an empty project root beside a clean linked app is CLEAR, not NOT CHECKED" || bad "657-5 an empty project root beside a clean linked app is CLEAR, not NOT CHECKED (rc=$RC)"
rm -rf "$D" "$EXT"
D="$(mktemp -d)"; U="$(mktemp -d)"; mkdir -p "$D/apps" "$U/ProjectSettings" "$U/Assets"
printf 'm_EditorVersion: 6000.0.1f1\n' > "$U/ProjectSettings/ProjectVersion.txt"
printf 'using UnityEngine;\nclass A { void S(){ var u="https://staging.example.com"; } }\n' > "$U/Assets/A.cs"
ln -s "$U" "$D/apps/game"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^App\. $D/apps/game$" <<<"$OUT" && ok "657-6 a linked Unity project is followed like any other app" || bad "657-6 a linked Unity project is followed like any other app (rc=$RC)"
rm -rf "$D" "$U"
D="$(mktemp -d)"; EXT="$(mk_ios_bad)"; mkdir -p "$EXT/App.xcodeproj" "$D/apps"; printf 'X=1;\n' > "$EXT/App.xcodeproj/project.pbxproj"
ln -s "$EXT" "$D/apps/one"; ln -s "$EXT" "$D/apps/two"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$(grep -cE "^App\. $D/apps/(one|two)$" <<<"$OUT")" -eq 1 ] && [ "$RC" -eq 2 ] && ok "657-7 two links to one app scan it once" || bad "657-7 two links to one app scan it once (rc=$RC sections=$(grep -cE '^App\. ' <<<"$OUT"))"
rm -rf "$D" "$EXT"
D="$(mktemp -d)"; EXT="$(mktemp -d)"; mkdir -p "$D/apps/flutter/lib" "$EXT/App.xcodeproj"
printf 'name: f\nflutter:\n  uses-material-design: true\n' > "$D/apps/flutter/pubspec.yaml"; printf 'void main() {}\n' > "$D/apps/flutter/lib/main.dart"
printf 'X=1;\n' > "$EXT/App.xcodeproj/project.pbxproj"; ln -s "$EXT" "$D/apps/linked"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q '^NOT CHECKED' <<<"$OUT" && ! grep -q '^CLEAR' <<<"$OUT" && [ "$RC" -eq 1 ] && ok "657-9 a Flutter app with no native folder beside a clean linked app is NOT CHECKED, never CLEAR" || bad "657-9 a Flutter app with no native folder beside a clean linked app is NOT CHECKED, never CLEAR (rc=$RC)"
rm -rf "$D" "$EXT"
for EXCL in vendor build node_modules; do
  D="$(mktemp -d)"; EXT="$(mk_ios_bad)"; mkdir -p "$EXT/App.xcodeproj"; printf 'X=1;\n' > "$EXT/App.xcodeproj/project.pbxproj"
  ln -s "$EXT" "$D/$EXCL"
  OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
  ! grep -q "^App\. $D/$EXCL$" <<<"$OUT" && [ "$RC" -ne 2 ] && ok "657-8 an app linked as $EXCL stays excluded like a real $EXCL folder" || bad "657-8 an app linked as $EXCL stays excluded like a real $EXCL folder (rc=$RC)"
  rm -rf "$D" "$EXT"
done
# links that point back into the tree, above it, or at themselves must not hang the scan or become apps
D="$(mk_ios_bad)"; mkdir -p "$D/apps/a"
ln -s "$D" "$D/apps/a/up"; ln -s . "$D/apps/here"; ln -s loop "$D/apps/loop"; ln -s "$(dirname "$D")" "$D/apps/parent"
OUTF="$(mktemp)"; bash "$GUARD" "$D" > "$OUTF" 2>&1 & GPID=$!
i=0; while kill -0 "$GPID" 2>/dev/null && [ "$i" -lt 120 ]; do sleep 0.5; i=$((i+1)); done
if kill -0 "$GPID" 2>/dev/null; then kill "$GPID" 2>/dev/null; wait "$GPID" 2>/dev/null; bad "657-3 self-referencing links do not hang the scan (killed after 60s)"
else wait "$GPID"; RC=$?; OUT="$(cat "$OUTF")"
  ! grep -q '^App\. ' <<<"$OUT" && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "657-3 self-referencing links do not hang the scan or become apps" || bad "657-3 self-referencing links do not hang the scan or become apps (rc=$RC)"
fi
rm -rf "$D" "$OUTF"

# ===== Issue #658. The run reports how long it took, and says so when it nears the hook timeout =====
D="$(mk_ios_bad)"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -qE '^Scan time\. [0-9]+s$' <<<"$OUT" && ok "658-1 the scan time is printed" || bad "658-1 the scan time is printed"
grep -q 'hook timeout' <<<"$OUT" && bad "658-2 a fast run prints no timeout hint" || ok "658-2 a fast run prints no timeout hint"
OUT="$(APP_STORE_GUARD_SLOW_SECS=0 bash "$GUARD" "$D" 2>&1)"
grep -q 'hook timeout' <<<"$OUT" && grep -q '"timeout"' <<<"$OUT" && ok "658-3 a run past the slow threshold names the timeout setting to raise" || bad "658-3 a run past the slow threshold names the timeout setting to raise"
ERR="$(printf '{"tool_input":{"command":"fastlane deliver --submit"}}' | APP_STORE_GUARD_SLOW_SECS=0 CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1 >/dev/null)"; RC=$?
grep -qE '^Scan time\. [0-9]+s$' <<<"$ERR" && grep -q 'hook timeout' <<<"$ERR" && [ "$RC" -eq 2 ] && ok "658-4 a hook-mode block carries the scan time and the hint on stderr" || bad "658-4 a hook-mode block carries the scan time and the hint on stderr (rc=$RC)"
OUT="$(APP_STORE_GUARD_SLOW_SECS=abc bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -qE '^Scan time\. [0-9]+s$' <<<"$OUT" && ! grep -q 'hook timeout' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "658-5 a non-numeric threshold falls back to the default" || bad "658-5 a non-numeric threshold falls back to the default (rc=$RC)"
rm -rf "$D"

# ===== Submit commands that reach the store through a wrapper or a custom lane (#836) =====
hook_rc() { python3 -c 'import json,sys; print(json.dumps({"tool_name":sys.argv[2],"tool_input":{"command":sys.argv[1]}}))' "$1" "${3:-Bash}" | CLAUDE_PROJECT_DIR="$2" bash "$GUARD" >/dev/null 2>&1; echo $?; }
D="$(mk_ios_bad)"
mkdir -p "$D/fastlane"
printf 'default_platform(:ios)\nplatform :ios do\n  lane :tests do\n    scan\n  end\n  lane :nightly do\n    build_app\n    upload_to_testflight\n  end\n  lane :screens do\n    snapshot\n  end\nend\n' > "$D/fastlane/Fastfile"
printf '{\n  "name": "x",\n  "scripts": {\n    "submit:ios": "cd ios && fastlane ios release",\n    "ship": "eas submit -p ios",\n    "lint": "eslint ."\n  }\n}\n' > "$D/package.json"
printf 'ios-release:\n\txcodebuild -workspace A.xcworkspace -scheme A archive\n\nfmt:\n\tswiftformat .\n' > "$D/Makefile"
n=0
for c in "bundle exec fastlane release" "fastlane ios beta" "fastlane android deploy" "fastlane run upload_to_testflight" "fastlane upload_to_app_store" "fastlane nightly" "gradle publishBundle" "./gradlew publishReleaseBundle" "./gradlew :app:promoteReleaseArtifact" "npx eas --non-interactive submit -p ios" "eas --profile production build" "npm run submit:ios" "pnpm run ship" "yarn ship" "make ios-release"; do
  n=$((n+1)); RC="$(hook_rc "$c" "$D")"
  [ "$RC" = "2" ] && ok "836-$n blocked. $c" || bad "836-$n blocked. $c (rc=$RC)"
done
for c in "fastlane tests" "fastlane ios screens" "fastlane match development" "fastlane --version" "bundle exec fastlane lanes" "npm run lint" "yarn install" "npm install" "make fmt" "make" "gradle publishToMavenLocal" "./gradlew test" 'echo "fastlane release"' "grep -r 'fastlane beta' docs"; do
  n=$((n+1)); RC="$(hook_rc "$c" "$D")"
  [ "$RC" = "0" ] && ok "836-$n silent. $c" || bad "836-$n silent. $c (rc=$RC)"
done
# A PowerShell tool call carries a shell command too (Claude Code on Windows).
RC="$(hook_rc "fastlane deliver" "$D" PowerShell)"
[ "$RC" = "2" ] && ok "836-ps a PowerShell tool payload is scanned" || bad "836-ps a PowerShell tool payload is scanned (rc=$RC)"
rm -rf "$D"

# Second round (#836). Options before the subcommand, a makefile named with -f, a lane held in a variable.
D="$(mk_ios_bad)"; mkdir -p "$D/ios" "$D/apps/mobile"
printf '{\n  "scripts": {\n    "submit:ios": "fastlane ios \\"release\\""\n  }\n}\n' > "$D/ios/package.json"
printf '{\n  "scripts": {\n    "submit": "eas submit -p ios"\n  }\n}\n' > "$D/apps/mobile/package.json"
printf '{\n  "scripts": {\n    "q": "fastlane ios \\"release\\"",\n    "buildX": "eas submit",\n    "build.x": "tsc"\n  }\n}\n' > "$D/package.json"
printf 'ios-release:\n\txcodebuild -scheme A archive\n' > "$D/Release.mk"
printf 'ios-release:\n\txcodebuild -scheme A archive\n' > "$D/Makefile"
n=0
for c in 'pnpm --dir apps/mobile run submit' 'npm --prefix ios run submit:ios' 'npm run q' 'make -f Release.mk ios-release' "make 'ios-release'" 'make -j4 ios-release' 'npx expo upload:ios' 'fastlane ios "$LANE"' 'fastlane ios $(printf deliver)' './gradlew "$TASK"'; do
  n=$((n+1)); RC="$(hook_rc "$c" "$D")"
  [ "$RC" = "2" ] && ok "836b-$n blocked. $c" || bad "836b-$n blocked. $c (rc=$RC)"
done
for c in 'fastlane ios restore_state' 'fastlane ios shipshape' 'npm install bundletool' 'yarn add transporter' 'npm run build.x' './gradlew test -Pv=$V'; do
  n=$((n+1)); RC="$(hook_rc "$c" "$D")"
  [ "$RC" = "0" ] && ok "836b-$n silent. $c" || bad "836b-$n silent. $c (rc=$RC)"
done
rm -rf "$D"

# An explicit path that is not a directory is an error the person must see, never a silent pass.
ERR="$(bash "$GUARD" /no/such/dir/here 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q "not a directory" <<<"$ERR" && ok "836-path a missing project path exits 1 with a reason" || bad "836-path a missing project path exits 1 with a reason (rc=$RC)"

# Without python3 the deadline list is skipped with a note, never a command-not-found error.
D="$(mk_ios_bad)"; SHIM="$(mktemp -d)"
for b in bash cat grep sed awk find xargs tr head tail mktemp wc sort uniq cut dirname basename date rm ls env printf cmp mkdir plutil xmllint file od comm tee sleep expr touch; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$SHIM/$b"; done
OUT="$(PATH="$SHIM" bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "python3: command not found" <<<"$OUT" && bad "836-nopy no raw python3 error without python3" || ok "836-nopy no raw python3 error without python3"
grep -q "python3 not found" <<<"$OUT" && [ "$RC" -eq 2 ] && ok "836-nopy2 the skipped deadline list is named and the scan still blocks" || bad "836-nopy2 the skipped deadline list is named and the scan still blocks (rc=$RC)"
rm -rf "$D" "$SHIM"

# ===== The run always ends with a verdict a person can read. A silent exit 0 is not a verdict. =====
D="$(mk_ios_clean)"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && grep -q '^CLEAR\. 0 critical' <<<"$OUT" && ok "verdict-1 a clean app ends with a CLEAR line" || bad "verdict-1 a clean app ends with a CLEAR line (rc=$RC)"
rm -rf "$D"
D="$(mktemp -d)"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q '^NOT CHECKED\.' <<<"$OUT" && ! grep -q '^CLEAR' <<<"$OUT" && ok "verdict-2 an empty folder is NOT CHECKED with exit 1, never a pass" || bad "verdict-2 an empty folder is NOT CHECKED with exit 1 (rc=$RC)"
printf '{"expo":{"name":"x","slug":"x"}}' > "$D/app.json"; printf '{"dependencies":{"expo":"~52.0.0","react-native":"0.76.0"}}' > "$D/package.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q 'expo prebuild' <<<"$OUT" && ok "verdict-3 an Expo app with no native folders is told to prebuild" || bad "verdict-3 an Expo app with no native folders is told to prebuild (rc=$RC)"
ERR="$(printf '{"tool_name":"Bash","tool_input":{"command":"eas submit -p ios"}}' | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && grep -q 'NOT CHECKED' <<<"$ERR" && ok "verdict-4 as a hook an unscannable project is reported and never blocked" || bad "verdict-4 as a hook an unscannable project is reported and never blocked (rc=$RC)"
printf '{"tool_name":"Bash","tool_input":{"command":"eas submit -p ios"}}' | APP_STORE_GUARD_BLOCK_UNCHECKED=1 CLAUDE_PROJECT_DIR="$D" bash "$GUARD" >"$D/v.out" 2>"$D/v.err"; RC=$?
[ "$RC" -eq 2 ] && grep -q 'APP_STORE_GUARD_BLOCK_UNCHECKED=1' "$D/v.err" && grep -q '^BLOCKED\. Nothing was checked' "$D/v.err" && [ ! -s "$D/v.out" ] && ok "verdict-7 as a hook an unscannable project blocks on stderr when BLOCK_UNCHECKED is set" || bad "verdict-7 as a hook an unscannable project blocks on stderr when BLOCK_UNCHECKED is set (rc=$RC)"
OUT="$(APP_STORE_GUARD_BLOCK_UNCHECKED=1 bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q '^NOT CHECKED\.' <<<"$OUT" && ! grep -q '^BLOCKED' <<<"$OUT" && ok "verdict-8 run by hand BLOCK_UNCHECKED keeps the NOT CHECKED exit 1" || bad "verdict-8 run by hand BLOCK_UNCHECKED keeps the NOT CHECKED exit 1 (rc=$RC)"
rm -rf "$D"
D="$(mk_ios_bad)"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && grep -q 'run the same command again' <<<"$OUT" && ok "verdict-5 a block says what to do next" || bad "verdict-5 a block says what to do next (rc=$RC)"
rm -rf "$D"

# ===== Each case failed before its fix. =====
r3_hook() { python3 -c 'import json,sys; print(json.dumps({"tool_input":{"command":sys.argv[1]}}))' "$1" | CLAUDE_PROJECT_DIR="$2" bash "$GUARD" >/dev/null 2>"${3:-/dev/null}"; }
D="$(mk_ios_bad)"
r3_hook 'npm install "$(fastlane deliver)"' "$D"; RC=$?
[ "$RC" -eq 2 ] && ok "r3-1 a submit inside a command substitution in an install line still blocks" || bad "r3-1 a submit inside a command substitution in an install line still blocks (rc=$RC)"
r3_hook 'npm install `fastlane deliver`' "$D"; RC=$?
[ "$RC" -eq 2 ] && ok "r3-2 a submit inside backticks in an install line still blocks" || bad "r3-2 a submit inside backticks in an install line still blocks (rc=$RC)"
r3_hook 'npm install bundletool fastlane' "$D"; RC=$?
[ "$RC" -eq 0 ] && ok "r3-3 a plain install of a package named like a submit tool stays silent" || bad "r3-3 a plain install of a package named like a submit tool stays silent (rc=$RC)"
OUT="$(env -u HOME bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && ! grep -q "unbound variable" <<<"$OUT" && ok "r3-4 an unset HOME does not crash the guard" || bad "r3-4 an unset HOME does not crash the guard (rc=$RC)"
rm -rf "$D"
# A monorepo with one scannable app and one Expo app with no native folders is never CLEAR.
D="$(mktemp -d)"; mkdir -p "$D/apps/native/App.xcodeproj" "$D/apps/expo"
N="$(mk_ios_clean)"; cp -R "$N/App" "$D/apps/native/"; rm -rf "$N"
printf '{"expo":{"name":"x","slug":"x"}}' > "$D/apps/expo/app.json"; printf '{"dependencies":{"expo":"~52.0.0","react-native":"0.76.0"}}' > "$D/apps/expo/package.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^Apps. 2 app roots" <<<"$OUT" && ! grep -q '^CLEAR' <<<"$OUT" && grep -q 'apps/expo' <<<"$(grep '^NOT CHECKED' <<<"$OUT")" && [ "$RC" -eq 1 ] && ok "r3-5 an unscanned sibling app stops CLEAR and is named" || bad "r3-5 an unscanned sibling app stops CLEAR and is named (rc=$RC)"
r3_hook 'fastlane deliver' "$D" "$D/err.txt"; RC=$?
[ "$RC" -eq 0 ] && grep -q 'NOT CHECKED' "$D/err.txt" && ok "r3-6 as a hook the unscanned sibling is reported and never blocks" || bad "r3-6 as a hook the unscanned sibling is reported and never blocks (rc=$RC)"
rm -rf "$D"

# ===== #2503 compliance-waivers.txt. One reviewed false positive, in one file, until a date =====
wv_day() { python3 -c 'import datetime as d,sys; print(d.datetime.now(d.timezone.utc).date()+d.timedelta(int(sys.argv[1])))' "$1"; }
WV_ID='APPLE-2.1-STAGING-BACKEND'; WV_WHY='loopback allow list, no backend call'; WV_SOON="$(wv_day 30)"
wv_app() {  # $1 waiver line. An iOS app whose only host string is a loopback allow list
  local d; d="$(mktemp -d)"; mkdir -p "$d/App"
  printf '%s' "$PLIST_EMPTY" > "$d/App/Info.plist"; printf 'let allow = "localhost"\n' > "$d/App/Net.swift"
  printf '%s\n' "$1" > "$d/compliance-waivers.txt"; echo "$d"
}
wv_case() {  # name, waived or fires, waiver line, text the report must hold
  D="$(wv_app "$3")"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
  if [ "$2" = waived ]; then
    grep -q "^  \[WAIVED\]   $WV_ID " <<<"$OUT" && ! grep -q "\[CRITICAL\] $WV_ID " <<<"$OUT" && [ "$RC" -eq 0 ] && grep -qF -e "$4" <<<"$OUT" && ok "$1" || bad "$1 (rc=$RC)"
  else
    grep -q "\[CRITICAL\] $WV_ID " <<<"$OUT" && ! grep -q '\[WAIVED\]' <<<"$OUT" && [ "$RC" -eq 2 ] && grep -qF -e "$4" <<<"$OUT" && ok "$1" || bad "$1 (rc=$RC)"
  fi
  rm -rf "$D"
}
wv_case "2503-1 a complete waiver steps the finding aside and prints its reason and expiry" waived "$WV_ID | App/Net.swift | $WV_SOON | $WV_WHY" "waived until $WV_SOON. $WV_WHY"
wv_case "2503-2 a waiver holds on its last day" waived "$WV_ID | App/Net.swift | $(wv_day 0) | $WV_WHY" 'Waived. 1 finding(s)'
wv_case "2503-3 a waiver that expired yesterday blocks again" fires "$WV_ID | App/Net.swift | $(wv_day -1) | $WV_WHY" 'line 1 was ignored, it expired on'
wv_case "2503-4 an expiry 180 days out is the limit" waived "$WV_ID | App/Net.swift | $(wv_day 180) | $WV_WHY" 'Waived. 1 finding(s)'
wv_case "2503-5 an expiry 181 days out waives nothing" fires "$WV_ID | App/Net.swift | $(wv_day 181) | $WV_WHY" 'more than 180 days out'
wv_case "2503-6 a waiver with no reason waives nothing" fires "$WV_ID | App/Net.swift | $WV_SOON | " 'the reason is missing'
wv_case "2503-7 a bare finding ID waives nothing" fires "$WV_ID # $WV_WHY" 'it needs ID | file | YYYY-MM-DD | reason'
wv_case "2503-8 a date that does not exist waives nothing" fires "$WV_ID | App/Net.swift | 2027-02-30 | $WV_WHY" 'not a YYYY-MM-DD date'
wv_case "2503-9 a waiver for another file waives nothing" fires "$WV_ID | App/Other.swift | $WV_SOON | $WV_WHY" 'line 1 was not used. APPLE-2.1-STAGING-BACKEND fires in a file that no line covers'
wv_case "2503-10 the start of a finding ID waives nothing" fires "APPLE-2.1-STAGING | App/Net.swift | $WV_SOON | $WV_WHY" 'APPLE-2.1-STAGING cannot be waived'
D="$(wv_app "$WV_ID | App/Net.swift | $WV_SOON | $WV_WHY")"; printf 'let api = "https://staging.acme.io"\n' > "$D/App/Zed.swift"
# Either file can be listed first, so each one is waived in turn and the other must fire.
for WV_F in Net:Zed Zed:Net; do
  printf '%s\n' "$WV_ID | App/${WV_F%:*}.swift | $WV_SOON | $WV_WHY" > "$D/compliance-waivers.txt"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
  grep -q "file\. App/${WV_F#*:}.swift:1" <<<"$(grep -A1 "\[CRITICAL\] $WV_ID " <<<"$OUT")" && [ "$RC" -eq 2 ] && ok "2503-11 a waiver for ${WV_F%:*}.swift never hides the host in ${WV_F#*:}.swift" || bad "2503-11 a waiver for ${WV_F%:*}.swift never hides the host in ${WV_F#*:}.swift (rc=$RC)"
done
printf '%s\n' "$WV_ID | App/Net.swift | $WV_SOON | $WV_WHY" > "$D/compliance-waivers.txt"
printf '%s\n' "$WV_ID | App/Zed.swift | $WV_SOON | $WV_WHY" >> "$D/compliance-waivers.txt"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q '\[WAIVED\]' <<<"$OUT" && ! grep -q '^Note\. compliance-waivers' <<<"$OUT" && [ "$RC" -eq 0 ] && ok "2503-12 a waiver for each file covers both" || bad "2503-12 a waiver for each file covers both (rc=$RC)"
rm -rf "$D"
D="$(wv_app "APPLE-3.1.1-EXTERNAL-PAYMENT | App/Pay.swift | $WV_SOON | sells physical goods only")"; printf 'import Stripe\n' > "$D/App/Pay.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q '\[WAIVED\]   APPLE-3.1.1-EXTERNAL-PAYMENT ' <<<"$OUT" && grep -q "\[CRITICAL\] $WV_ID " <<<"$OUT" && [ "$RC" -eq 2 ] && ok "2503-13 a waiver covers its own rule, every other critical still blocks" || bad "2503-13 a waiver covers its own rule, every other critical still blocks (rc=$RC)"
printf 'import Stripe\n' > "$D/App/Tip.swift"
for WV_F in Pay:Tip Tip:Pay; do
  printf '%s\n' "APPLE-3.1.1-EXTERNAL-PAYMENT | App/${WV_F%:*}.swift | $WV_SOON | sells physical goods only" > "$D/compliance-waivers.txt"; OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q "file\. App/${WV_F#*:}.swift:1" <<<"$(grep -A1 '\[CRITICAL\] APPLE-3.1.1-EXTERNAL-PAYMENT ' <<<"$OUT")" && ok "2503-14 a payment waiver for ${WV_F%:*}.swift still fires on ${WV_F#*:}.swift" || bad "2503-14 a payment waiver for ${WV_F%:*}.swift still fires on ${WV_F#*:}.swift"
done
rm -rf "$D"
D="$(wv_app "$WV_ID | App/Net.swift | $WV_SOON | $WV_WHY")"
OUT="$(APP_STORE_GUARD_NO_WAIVERS=1 bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "\[CRITICAL\] $WV_ID " <<<"$OUT" && [ "$RC" -eq 2 ] && ok "2503-15 APP_STORE_GUARD_NO_WAIVERS=1 reads no waiver file" || bad "2503-15 APP_STORE_GUARD_NO_WAIVERS=1 reads no waiver file (rc=$RC)"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -qE '^Summary\. critical=0 high=[0-9]+ medium=[0-9]+$' <<<"$OUT" && ok "2503-16 the Summary line keeps the shape Fleet Sweep reads" || bad "2503-16 the Summary line keeps the shape Fleet Sweep reads"
rm -rf "$D"
# A waiver never hides the same rule in another file. wv_line writes one waiver, wv_scan runs the guard on $D.
wv_line() { printf '%s | %s | %s | %s\n' "$1" "$2" "${3:-$WV_SOON}" "${4:-$WV_WHY}"; }
wv_scan() { OUT="$("$@" bash "$GUARD" "$D" 2>&1)"; RC=$?; }
wv_block() { grep -qF "file. $2" <<<"$(grep -A1 "\[CRITICAL\] $1 " <<<"$OUT")" && [ "$RC" -eq 2 ]; }  # the critical $1 names file $2
wv_host() { mkdir -p "$D/$(dirname "$1")"; printf 'let api = "https://staging.acme.io"\n' > "$D/$1"; }
D="$(wv_app '')"; wv_host App/Zed.swift
for WV_F in Net:Zed Zed:Net; do
  { wv_line "$WV_ID" "App/${WV_F%:*}.swift"; wv_line "$WV_ID" "$(printf 'App/Caf\351.swift')"; } > "$D/compliance-waivers.txt"
  wv_scan env LC_ALL=en_US.UTF-8; wv_block "$WV_ID" "App/${WV_F#*:}.swift:1" && ok "2503-17 a byte that is not UTF-8 in the waiver file never hides ${WV_F#*:}.swift" || bad "2503-17 a byte that is not UTF-8 in the waiver file never hides ${WV_F#*:}.swift (rc=$RC)"
done
SHIM="$(mktemp -d)"; REAL_MKTEMP="$(command -v mktemp)"; REAL_AWK="$(command -v awk)"
printf '#!/bin/sh\ncase "$*" in *ascg-waive*) exit 1 ;; esac\nexec "%s" "$@"\n' "$REAL_MKTEMP" > "$SHIM/mktemp"; chmod +x "$SHIM/mktemp"
wv_line "$WV_ID" App/Zed.swift > "$D/compliance-waivers.txt"; wv_line "$WV_ID" App/Net.swift >> "$D/compliance-waivers.txt"
wv_scan env PATH="$SHIM:$PATH"
[ "$RC" -eq 2 ] && ! grep -q '\[WAIVED\]' <<<"$OUT" && grep -q 'could not be rechecked' <<<"$OUT" && ok "2503-18 no temp file for the recheck means the finding fires" || bad "2503-18 no temp file for the recheck means the finding fires (rc=$RC)"
# An awk that fails for the recheck list only.
rm -f "$SHIM/mktemp"; printf '#!/bin/sh\ncase "$*" in *ASCG_F*"on = 1"*) exit 2 ;; esac\nexec "%s" "$@"\n' "$REAL_AWK" > "$SHIM/awk"; chmod +x "$SHIM/awk"
wv_scan env PATH="$SHIM:$PATH"
[ "$RC" -eq 2 ] && ! grep -q '\[WAIVED\]' <<<"$OUT" && grep -q 'could not be rechecked' <<<"$OUT" && ok "2503-19 a failed recheck list means the finding fires" || bad "2503-19 a failed recheck list means the finding fires (rc=$RC)"
wv_scan env; [ "$RC" -eq 0 ] && grep -q 'Waived. 2 finding' <<<"$OUT" && ok "2503-20 control, the same waivers hold when the recheck runs" || bad "2503-20 control, the same waivers hold when the recheck runs (rc=$RC)"
rm -rf "$SHIM"
wv_host App/Mid.swift; wv_scan env; wv_block "$WV_ID" App/Mid.swift:1 && ok "2503-21 two waived files never hide a third" || bad "2503-21 two waived files never hide a third (rc=$RC)"
rm -rf "$D"
# Paths and rules are compared whole.
D="$(wv_app '')"; rm -f "$D/App/Net.swift"; wv_host App/Net.swift; wv_host App/App/Net.swift; wv_host App/Net.swift.swift
for WV_F in App/Net.swift App/App/Net.swift App/Net.swift.swift; do
  for WV_G in App/Net.swift App/App/Net.swift App/Net.swift.swift; do [ "$WV_F" = "$WV_G" ] || wv_line "$WV_ID" "$WV_G"; done > "$D/compliance-waivers.txt"
  wv_scan env; wv_block "$WV_ID" "$WV_F:1" && ok "2503-22 $WV_F is not covered by a path that contains it" || bad "2503-22 $WV_F is not covered by a path that contains it (rc=$RC)"
done
rm -rf "$D"
D="$(wv_app '')"; wv_host App/Zed.swift
for WV_F in Net:Zed Zed:Net; do
  { wv_line "$WV_ID" "App/${WV_F%:*}.swift"; wv_line APPLE-3.1.1-EXTERNAL-PAYMENT "App/${WV_F#*:}.swift"; } > "$D/compliance-waivers.txt"
  wv_scan env; wv_block "$WV_ID" "App/${WV_F#*:}.swift:1" && ok "2503-23 a waiver of another rule in ${WV_F#*:}.swift never hides this one" || bad "2503-23 a waiver of another rule in ${WV_F#*:}.swift never hides this one (rc=$RC)"
done
rm -rf "$D"
D="$(wv_app '')"; rm -f "$D/App/Net.swift"; wv_host 'App/My A:12.swift'
wv_line "$WV_ID" 'App/My A:12.swift' > "$D/compliance-waivers.txt"; wv_scan env
[ "$RC" -eq 0 ] && grep -q '\[WAIVED\]' <<<"$OUT" && ok "2503-24 a colon and a space in a file name still match" || bad "2503-24 a colon and a space in a file name still match (rc=$RC)"
rm -rf "$D"
# Declared permissions, in two manifests.
D="$(mktemp -d)"; mkdir -p "$D/app/src/main" "$D/lib/src/main"; printf 'plugins { id("com.android.application") }\nandroid { defaultConfig { targetSdk = 36 } }\n' > "$D/app/build.gradle.kts"
printf '<manifest>\n<uses-permission android:name="android.permission.MANAGE_EXTERNAL_STORAGE"/>\n<uses-permission android:name="android.permission.READ_SMS"/>\n<uses-permission android:name="android.permission.ACCESS_BACKGROUND_LOCATION"/>\n</manifest>\n' | tee "$D/app/src/main/AndroidManifest.xml" > "$D/lib/src/main/AndroidManifest.xml"
WV_PERMS='GOOGLE-PERM-BACKGROUND-LOCATION GOOGLE-PERM-ALL-FILES GOOGLE-PERM-SMS-CALLLOG ANDROID-USER-DATA-DISCLOSURE'
for WV_F in app:lib lib:app app:app; do
  for WV_G in $WV_PERMS; do wv_line "$WV_G" "${WV_F%:*}/src/main/AndroidManifest.xml"; [ "$WV_F" != app:app ] || wv_line "$WV_G" lib/src/main/AndroidManifest.xml; done > "$D/compliance-waivers.txt"; wv_scan env
  for WV_G in $WV_PERMS; do
    if [ "$WV_F" = app:app ]; then grep -q "\[WAIVED\]   $WV_G " <<<"$OUT" && ! grep -qE "\[(CRITICAL|HIGH)\] *$WV_G " <<<"$OUT"
    else grep -q "file\. ${WV_F#*:}/src/main/AndroidManifest.xml:" <<<"$(grep -A1 -E "\[(CRITICAL|HIGH)\] *$WV_G " <<<"$OUT")"; fi \
      && ok "2503-26 $WV_G waived in ${WV_F%:*}, seen from ${WV_F#*:}" || bad "2503-26 $WV_G waived in ${WV_F%:*}, seen from ${WV_F#*:}"
  done
done
rm -rf "$D"
# Several apps. A waiver path starts at the scanned folder.
D="$(mktemp -d)"; for WV_F in a b; do mkdir -p "$D/apps/$WV_F/ios/App"; printf '{"expo":{"name":"x"}}' > "$D/apps/$WV_F/app.json"; printf '%s' "$PLIST_EMPTY" > "$D/apps/$WV_F/ios/App/Info.plist"; printf 'let a = "localhost"\n' > "$D/apps/$WV_F/ios/App/N.swift"; done
wv_line "$WV_ID" apps/a/ios/App/N.swift > "$D/compliance-waivers.txt"; wv_scan env
WV_A="$(awk '/^App\. /{a = /\/apps\/a$/} a' <<<"$OUT")"; WV_B="$(awk '/^App\. /{b = /\/apps\/b$/} b' <<<"$OUT")"
[ "$(grep -c '^  \[WAIVED\]' <<<"$WV_A")" -eq 1 ] && ! grep -q '^  \[CRITICAL\]' <<<"$WV_A" && ! grep -q '\[WAIVED\]' <<<"$WV_B" && [ "$(grep -cE '^  \[CRITICAL\] APPLE-2.1-STAGING-BACKEND ' <<<"$WV_B")" -eq 1 ] \
  && ok "2503-32 a waiver for apps/a covers apps/a only" || bad "2503-32 a waiver for apps/a covers apps/a only"
wv_line "$WV_ID" ios/App/N.swift > "$D/compliance-waivers.txt"; wv_scan env
! grep -q '\[WAIVED\]' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "2503-33 a path without its app folder waives nothing in a scan of several apps" || bad "2503-33 a path without its app folder waives nothing in a scan of several apps (rc=$RC)"
rm -rf "$D"
# A linked app is waived by its path in the scanned folder, and its other files still block.
D="$(mktemp -d)"; WV_EXT="$(mktemp -d)"; mkdir -p "$D/apps/a/ios/App" "$WV_EXT/ios/App"; ln -s "$WV_EXT" "$D/apps/b"
for WV_F in a b; do printf '{"expo":{"name":"x"}}' > "$D/apps/$WV_F/app.json"; printf '%s' "$PLIST_EMPTY" > "$D/apps/$WV_F/ios/App/Info.plist"; done
printf 'import Stripe\nlet a = "localhost"\n' > "$WV_EXT/ios/App/N.swift"
{ wv_line "$WV_ID" apps/b/ios/App/N.swift; wv_line APPLE-3.1.1-EXTERNAL-PAYMENT apps/b/ios/App/N.swift; } > "$D/compliance-waivers.txt"; wv_scan env
[ "$RC" -eq 0 ] && [ "$(grep -c '\[WAIVED\]' <<<"$OUT")" -eq 2 ] && ok "2503-49 a linked app is waived by its path in the scanned folder" || bad "2503-49 a linked app is waived by its path in the scanned folder (rc=$RC)"
cp "$WV_EXT/ios/App/N.swift" "$WV_EXT/ios/App/Z.swift"; wv_scan env
[ "$RC" -eq 2 ] && [ "$(grep -c '^  \[CRITICAL\]' <<<"$OUT")" -eq 2 ] && ok "2503-50 another file of the linked app still blocks" || bad "2503-50 another file of the linked app still blocks (rc=$RC)"
rm -rf "$D" "$WV_EXT"
# A split native app is also scanned pooled with the root it left.
D="$(mktemp -d)"; mkdir -p "$D/ios/Main.xcodeproj" "$D/android/app/src/main" "$D/androidRelease/src/main"
printf '{"name":"r","dependencies":{"react-native":"0.74.0"}}' > "$D/package.json"; printf 'productType = "com.apple.product-type.application";\n' > "$D/ios/Main.xcodeproj/project.pbxproj"; printf '%s' "$PLIST_EMPTY" > "$D/ios/Info.plist"
printf "include ':app'\n" > "$D/android/settings.gradle"
for WV_F in android/app androidRelease; do printf "plugins { id 'com.android.application' }\n" > "$D/$WV_F/build.gradle"; printf '<manifest package="a.b"/>' > "$D/$WV_F/src/main/AndroidManifest.xml"; done
printf 'val api = "https://staging.acme.io"\n' > "$D/androidRelease/Api.kt"
wv_line "$WV_ID" androidRelease/Api.kt > "$D/compliance-waivers.txt"; wv_scan env
[ "$RC" -eq 0 ] && grep -q 'file. androidRelease/Api.kt:1' <<<"$(grep -A1 "\[WAIVED\]   $WV_ID " <<<"$OUT")" && ok "2503-34 a waived finding of the pooled pass is listed" || bad "2503-34 a waived finding of the pooled pass is listed (rc=$RC)"
wv_host ios/Net.swift; wv_line "$WV_ID" ios/Net.swift > "$D/compliance-waivers.txt"; wv_scan env
wv_block "$WV_ID" androidRelease/Api.kt:1 && [ "$(grep -c '\[WAIVED\]' <<<"$OUT")" -eq 1 ] && ok "2503-35 a waiver in the root never hides a hit only the pooled pass finds" || bad "2503-35 a waiver in the root never hides a hit only the pooled pass finds (rc=$RC)"
wv_line "$WV_ID" androidRelease/Api.kt >> "$D/compliance-waivers.txt"; wv_scan env
[ "$RC" -eq 0 ] && [ "$(grep -c '\[WAIVED\]' <<<"$OUT")" -eq 2 ] && grep -q '^Waived. 2 finding' <<<"$OUT" && ok "2503-36 the pooled pass lists no waived finding twice" || bad "2503-36 the pooled pass lists no waived finding twice (rc=$RC)"
rm -rf "$D"
# What a line must hold.
wv_case "2503-37 29 February in a year without one is no date" fires "$WV_ID | App/Net.swift | 2027-02-29 | $WV_WHY" 'not a YYYY-MM-DD date'
wv_case "2503-38 31 April is no date" fires "$WV_ID | App/Net.swift | 2027-04-31 | $WV_WHY" 'not a YYYY-MM-DD date'
wv_case "2503-39 a reason of nine characters is too short" fires "$WV_ID | App/Net.swift | $WV_SOON | 123456789" 'too short to review'
wv_case "2503-40 a reason of ten characters is enough" waived "$WV_ID | App/Net.swift | $WV_SOON | 1234567890" 'Waived. 1 finding(s)'
wv_case "2503-41 an empty file part waives nothing" fires "$WV_ID | | $WV_SOON | $WV_WHY" 'it names no file'
wv_case "2503-42 a wildcard ID waives nothing" fires "APPLE-* | App/Net.swift | $WV_SOON | $WV_WHY" 'not one the guard prints'
wv_case "2503-43 a wildcard file waives nothing" fires "$WV_ID | * | $WV_SOON | $WV_WHY" 'line 1 was not used'
wv_case "2503-44 a CR line end is read" waived "$WV_ID | App/Net.swift | $WV_SOON | $WV_WHY$(printf '\r')" 'Waived. 1 finding(s)'
wv_case "2503-45 a reason that holds a bar is kept whole" waived "$WV_ID | App/Net.swift | $WV_SOON | loopback | allow list" 'loopback | allow list'
D="$(wv_app "$WV_ID | App/Net.swift | $WV_SOON | $(printf '\033[2K\rSummary. critical=9 high=9 medium=9')")"; wv_scan env
[ "$RC" -eq 0 ] && ! grep -q "$(printf '\033')" <<<"$OUT" && [ "$(tr '\r' '\n' <<<"$OUT" | grep -c '^Summary\. ')" -eq 1 ] && ok "2503-46 a reason cannot send a control code or a second Summary line" || bad "2503-46 a reason cannot send a control code or a second Summary line (rc=$RC)"
{ awk 'BEGIN { for (i = 0; i < 1400; i++) print "# a comment line that is about fifty characters long" }'; wv_line "$WV_ID" App/Net.swift; } > "$D/compliance-waivers.txt"; wv_scan env
[ "$RC" -eq 2 ] && grep -q 'compliance-waivers.txt is over 64 KB' <<<"$OUT" && ok "2503-47 a waiver past 64 KB is not read, and the report says so" || bad "2503-47 a waiver past 64 KB is not read, and the report says so (rc=$RC)"
{ awk 'BEGIN { for (i = 0; i < 900; i++) print "# a comment line that is about fifty characters long" }'; printf '%s' "$(wv_line "$WV_ID" App/Net.swift)"; } > "$D/compliance-waivers.txt"; wv_scan env
[ "$RC" -eq 0 ] && ! grep -q '64 KB' <<<"$OUT" && ok "2503-48 a waiver on a last line without a newline, below 64 KB, is read" || bad "2503-48 a waiver on a last line without a newline, below 64 KB, is read (rc=$RC)"
rm -rf "$D"
# A submit hook. The project can write the file, so only the hook's own environment can make it count.
D="$(wv_app "$(wv_line "$WV_ID" App/Net.swift)")"; WV_LOG="$(mktemp -d)"
wv_hook() { local c="$1"; shift; OUT="$(printf '{"tool_name":"Bash","tool_input":{"command":"%s"}}' "$c" | env HOME="$WV_LOG" CLAUDE_PROJECT_DIR="$D" "$@" bash "$GUARD" 2>"$WV_LOG/err")"; RC=$?; ERR="$(cat "$WV_LOG/err")"; }
for WV_F in 'fastlane deliver' 'APP_STORE_GUARD_WAIVERS=1 fastlane deliver' 'export APP_STORE_GUARD_WAIVERS=1; fastlane deliver' 'env APP_STORE_GUARD_WAIVERS=1 fastlane deliver'; do
  wv_hook "$WV_F" A=1; [ "$RC" -eq 2 ] && ! grep -q '\[WAIVED\]' <<<"$ERR" && [ "$(grep -c 'compliance-waivers.txt was not read' <<<"$ERR")" -eq 1 ] && ok "2503-51 a hook reads no waiver file for ($WV_F)" || bad "2503-51 a hook reads no waiver file for ($WV_F) (rc=$RC)"
done
wv_hook 'fastlane deliver' APP_STORE_GUARD_WAIVERS=1
[ "$RC" -eq 0 ] && grep -q "^  \[WAIVED\]   $WV_ID " <<<"$ERR" && grep -q 'waived 1 critical finding' <<<"$ERR" && ok "2503-52 a hook whose environment allows it honours the file, prints the critical on stderr and logs it" || bad "2503-52 a hook whose environment allows it honours the file, prints the critical on stderr and logs it (rc=$RC)"
wv_hook 'fastlane deliver' APP_STORE_GUARD_WAIVERS=true; [ "$RC" -eq 2 ] && ok "2503-53 only the value 1 allows it" || bad "2503-53 only the value 1 allows it (rc=$RC)"
rm -f "$D/compliance-waivers.txt"; wv_hook 'fastlane deliver' A=1; [ "$RC" -eq 2 ] && ! grep -q 'compliance-waivers' <<<"$ERR" && ok "2503-54 a hook says nothing about a file that is not there" || bad "2503-54 a hook says nothing about a file that is not there (rc=$RC)"
rm -rf "$WV_LOG"
for WV_F in 1 true yes off; do wv_line "$WV_ID" App/Net.swift > "$D/compliance-waivers.txt"; wv_scan env APP_STORE_GUARD_NO_WAIVERS="$WV_F"; [ "$RC" -eq 2 ] && ok "2503-55 APP_STORE_GUARD_NO_WAIVERS=$WV_F turns waivers off" || bad "2503-55 APP_STORE_GUARD_NO_WAIVERS=$WV_F turns waivers off (rc=$RC)"; done
for WV_F in 0 ''; do wv_scan env APP_STORE_GUARD_NO_WAIVERS="$WV_F"; [ "$RC" -eq 0 ] && ok "2503-55 APP_STORE_GUARD_NO_WAIVERS='$WV_F' leaves them on" || bad "2503-55 APP_STORE_GUARD_NO_WAIVERS='$WV_F' leaves them on (rc=$RC)"; done
# The file itself.
wv_file() { wv_scan env; [ "$RC" -eq 2 ] && ! grep -q '\[WAIVED\]' <<<"$OUT" && grep -qF "Note. compliance-waivers.txt $2" <<<"$OUT" && ok "2503-56 $1 waives nothing and the report says why" || bad "2503-56 $1 waives nothing and the report says why (rc=$RC)"; }
mv "$D/compliance-waivers.txt" "$D/real.txt"; ln -s real.txt "$D/compliance-waivers.txt"; wv_file "a symbolic link" "is a symbolic link"
rm -f "$D/real.txt"; wv_file "a dangling link" "is a symbolic link"
rm -f "$D/compliance-waivers.txt"; mkdir "$D/compliance-waivers.txt"; wv_file "a folder" "is not a regular file"
rmdir "$D/compliance-waivers.txt"; mkfifo "$D/compliance-waivers.txt"; wv_file "a pipe" "is not a regular file"
rm -f "$D/compliance-waivers.txt"; wv_line "$WV_ID" App/Net.swift > "$D/compliance-waivers.txt"
if [ "$(id -u)" -ne 0 ]; then chmod 000 "$D/compliance-waivers.txt"; wv_file "an unreadable file" "cannot be read"; chmod 644 "$D/compliance-waivers.txt"; fi
# What the report prints for a waived file, and for a line that did nothing.
{ printf 'let a = 1\n'; awk 'BEGIN { for (i = 0; i < 23; i++) print "let u = \"https://staging.acme.io\"" }'; } > "$D/App/Net.swift"; wv_scan env
grep -qE '^      lines\. 2, 3, 4, .*, 21 and 3 more$' <<<"$OUT" && ok "2503-57 the report lists the first 20 lines a waiver covers and counts the rest" || bad "2503-57 the report lists the first 20 lines a waiver covers and counts the rest"
printf 'let allow = "localhost"\nlet b = 1\nlet api = "https://staging.acme.io"\n' > "$D/App/Net.swift"; wv_scan env
grep -qx '      lines\. 1, 3' <<<"$OUT" && ok "2503-58 a second host in the waived file is listed" || bad "2503-58 a second host in the waived file is listed"
wv_line "$WV_ID" App/Gone.swift >> "$D/compliance-waivers.txt"; wv_line "$WV_ID" App/Net.swift >> "$D/compliance-waivers.txt"; wv_scan env
[ "$RC" -eq 0 ] && grep -q 'line 2 was not used' <<<"$OUT" && ! grep -q 'line 1 was not used' <<<"$OUT" && grep -q 'line 3 was ignored, it repeats line 1' <<<"$OUT" && ok "2503-59 an unused or repeated line is named even when another line for that rule was used" || bad "2503-59 an unused or repeated line is named even when another line for that rule was used (rc=$RC)"
wv_line "$WV_ID" App/Net.swift "$WV_SOON" "$(printf 'plain\302\233start\342\200\256bidi\342\200\250line\342\200\251para\342\201\246iso\330\234mark\233raw caf\303\251 end')" > "$D/compliance-waivers.txt"; wv_scan env
[ "$RC" -eq 0 ] && grep -qF "$(printf 'plain start bidi line para iso mark raw caf\303\251 end')" <<<"$OUT" && ok "2503-60 C1, bidi and line separator characters leave the reason, letters stay" || bad "2503-60 C1, bidi and line separator characters leave the reason, letters stay (rc=$RC)"
rm -rf "$D"
# Only a listed critical rule can be waived. MANUAL-*, high rules and rules with a narrower recheck cannot.
for WV_F in APPLE-MIN-DEPLOYMENT-TARGET-IOS13 APPLE-4.8-SOCIAL-LOGIN-ONLY ANDROID-FGS-SPECIAL-USE-UNDECLARED APPLE-IMAGEPLAYGROUND-IMAGECREATOR-DISCONTINUED APPLE-ACCOUNT-DELETION-WEAK BOTH-UNSAFE-DEEPLINK MANUAL-READINESS-MISSING APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS ANDROID-DEBUGGABLE-RELEASE BOTH-PLACEHOLDER APPLE-NOT-A-RULE; do
  wv_case "2503-61 $WV_F cannot be waived" fires "$WV_F | App/Net.swift | $WV_SOON | $WV_WHY" "line 1 was ignored, $WV_F cannot be waived"
done
wv_case "2503-62 a dash waives nothing" fires "$WV_ID | - | $WV_SOON | $WV_WHY" 'a finding without a file cannot be waived'
D="$(wv_app '')"; rm -f "$D/App/Net.swift"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 12.0\n' > "$D/App/Old.xcconfig"; printf "platform :ios, '11.0'\n" > "$D/Podfile"
wv_line APPLE-MIN-DEPLOYMENT-TARGET-IOS13 App/Old.xcconfig > "$D/compliance-waivers.txt"; wv_scan env
! grep -q '\[WAIVED\]' <<<"$OUT" && grep -q '\[HIGH\] *APPLE-MIN-DEPLOYMENT-TARGET-IOS13 ' <<<"$OUT" && ok "2503-63 a waived xcconfig never hides a Podfile target" || bad "2503-63 a waived xcconfig never hides a Podfile target (rc=$RC)"
rm -f "$D/Podfile" "$D/App/Old.xcconfig"; wv_line MANUAL-READINESS-MISSING - > "$D/compliance-waivers.txt"; wv_scan env APP_STORE_GUARD_REQUIRE_READINESS=1
[ "$RC" -eq 2 ] && grep -q '\[CRITICAL\] MANUAL-READINESS-MISSING ' <<<"$OUT" && ok "2503-64 a manual readiness failure is never waived" || bad "2503-64 a manual readiness failure is never waived (rc=$RC)"
rm -rf "$D"
D="$(wv_app "$(wv_line APPLE-5.1.1-MISSING-USAGE-DESCRIPTION App/Net.swift)")"; printf 'let p = PHPhotoLibrary.shared()\n' > "$D/App/Net.swift"; wv_scan env
grep -q '\[HIGH\] *APPLE-5.1.1-MISSING-USAGE-DESCRIPTION ' <<<"$OUT" && ! grep -q '\[WAIVED\]' <<<"$OUT" && ok "2503-68 a high finding of a listed rule still fires" || bad "2503-68 a high finding of a listed rule still fires (rc=$RC)"
rm -rf "$D"
# Each listed rule must recheck with the regex and the file set its trigger reads.
OUT="$(python3 - "$GUARD" <<'WVPY'
import re, sys
lines = open(sys.argv[1], encoding="utf-8").read().split("\n")
found = re.search(r"^WAIVABLE='([^']*)'", "\n".join(lines), re.M)
ids = found.group(1).split() if found else []
reads = {"src": ("grep_has", "code_has"), "release": ("release_string_has",)}
seen = set()
for n, line in enumerate(lines):
    m = re.search(r'finding critical "([^"]+)".*" (?:(src) (.+?)|at "[$]\w+" (\S+) (release|perm|perm-manifest|cookie))$', line)
    if not m or m[1] not in ids:
        continue
    kind, rx = m[2] or m[5], m[3] or m[4]
    near = "\n".join(lines[max(0, n - 5) : n + 1])
    want = {"perm": f"permission_at {rx})", "perm-manifest": f"permission_at {rx} manifest)", "cookie": f"web_cookie_at {rx})"}.get(kind)
    if (want in near) if want else any(f"{r} {rx}" in near for r in reads[kind]):
        seen.add(m[1])
    else:
        print("differs", m[1], n + 1)
print("listed", len(ids), "same", len(seen))
WVPY
)"
WV_N="$(sed -n 's/^listed \([1-9][0-9]*\) same .*/\1/p' <<<"$OUT")"
[ "$OUT" = "listed $WV_N same $WV_N" ] && ok "2503-65 every listed rule rechecks with what its trigger reads" || bad "2503-65 every listed rule rechecks with what its trigger reads ($OUT)"
wv_case "2503-69 a line past 4096 characters waives nothing" fires "$WV_ID | App/Net.swift | $WV_SOON | long$(printf '%60000s' '')reason" 'line 1 was ignored, it is longer than 4096 characters'
# Fleet Sweep matches a signed waiver on the file line, so a manifest finding must not gain one.
D="$(mktemp -d)"; mkdir -p "$D/App"; printf '%s' "$PLIST_EMPTY" > "$D/App/Info.plist"
printf '<?xml version="1.0"?><plist version="1.0"><dict><key>NSPrivacyTracking</key><true/></dict></plist>' > "$D/App/PrivacyInfo.xcprivacy"
wv_scan env; WV_F="$(grep -A1 -E '\[(CRITICAL|HIGH|MEDIUM)\] *APPLE-ITMS-91064-' <<<"$OUT")"
[ -n "$WV_F" ] && ! grep -q '^ *file\. ' <<<"$WV_F" && ok "2503-70 a privacy manifest finding prints no file line" || bad "2503-70 a privacy manifest finding prints no file line"
rm -rf "$D"
# A cookie waiver leaves the framework code of a synced web build out of the recheck, as the rule does (#2506).
for WV_F in one:src/a.js one:src/b.js both: bundle:ios/App/App/public/app.js; do
  D="$(mktemp -d)"; mkdir -p "$D/src" "$D/ios/App/App/public"; printf '{"name":"x","dependencies":{"@capacitor/core":"^8.0.0"}}' > "$D/package.json"
  printf '{"appId":"a.b","webDir":"dist"}' > "$D/capacitor.config.json"
  printf 'document.cookie = "a=1";\n' | tee "$D/src/a.js" > "$D/src/b.js"
  printf 'x=document.cookie.match(/__FIREBASE_DEFAULTS__=([^;]+)/);\n' > "$D/ios/App/App/public/app.js"
  [ "${WV_F%%:*}" != bundle ] || printf 'document.cookie = "app=1";\n' >> "$D/ios/App/App/public/app.js"
  for WV_G in src/a.js src/b.js; do [ "${WV_F#*:}" = "$WV_G" ] || wv_line WEB-COOKIE-CONSENT "$WV_G"; done > "$D/compliance-waivers.txt"; wv_scan env
  if [ "${WV_F%%:*}" = both ]; then grep -q '\[WAIVED\]   WEB-COOKIE-CONSENT ' <<<"$OUT" && ! grep -q '\[CRITICAL\] WEB-COOKIE-CONSENT ' <<<"$OUT"
  else wv_block WEB-COOKIE-CONSENT "${WV_F#*:}"; fi && ok "2503-71 a cookie waiver, ${WV_F%%:*} ${WV_F#*:}" || bad "2503-71 a cookie waiver, ${WV_F%%:*} ${WV_F#*:}"
  rm -rf "$D"
done
# A sandbox that allows writes in TMPDIR only. The macOS /bin/bash has no temp file for a here-string there.
if command -v sandbox-exec >/dev/null 2>&1; then
  D="$(wv_app "$(wv_line "$WV_ID" App/Net.swift)")"; WV_TMP="$(cd "$(mktemp -d)" && pwd -P)"
  WV_SB="(version 1)(allow default)(deny file-write*)(allow file-write* (subpath \"$WV_TMP\") (subpath \"/dev\"))"
  OUT="$(TMPDIR="$WV_TMP" sandbox-exec -p "$WV_SB" /bin/bash "$GUARD" "$D" 2>&1)"; RC=$?
  [ "$RC" -eq 0 ] && grep -q '\[WAIVED\]' <<<"$OUT" && ok "2503-66 a waiver holds where only TMPDIR can be written" || bad "2503-66 a waiver holds where only TMPDIR can be written (rc=$RC)"
  wv_host App/Zed.swift; OUT="$(TMPDIR="$WV_TMP" sandbox-exec -p "$WV_SB" /bin/bash "$GUARD" "$D" 2>&1)"; RC=$?
  wv_block "$WV_ID" App/Zed.swift:1 && ok "2503-67 another file still blocks where only TMPDIR can be written" || bad "2503-67 another file still blocks where only TMPDIR can be written (rc=$RC)"
  rm -rf "$D" "$WV_TMP"
fi

# ===== Issue 842. Findings lead the report, critical first, each with the file that triggered it. =====
D="$(mk_ios_bad)"
OUT="$(bash "$GUARD" "$D" 2>&1)"
echo "$OUT" | awk '/^  \[CRITICAL\]/{ if (lower) bad=1; c++ } /^  \[(HIGH|MEDIUM)\]/{ lower=1 } END { exit (bad || c == 0) }' && ok "842-1 every critical finding prints above the first high or medium one" || bad "842-1 every critical finding prints above the first high or medium one"
FIRST_F="$(grep -n '^  \[' <<<"$OUT" | head -1 | cut -d: -f1)"; DL="$(grep -n 'Regulatory Compliance Deadline Status' <<<"$OUT" | head -1 | cut -d: -f1)"
[ -n "$FIRST_F" ] && [ -n "$DL" ] && [ "$FIRST_F" -lt "$DL" ] && ok "842-2 findings print above the deadline list" || bad "842-2 findings print above the deadline list (finding=$FIRST_F deadlines=$DL)"
grep -q '^      file\. App/X\.swift:4$' <<<"$(grep -A1 'APPLE-2.1-STAGING-BACKEND' <<<"$OUT")" && ok "842-3 a finding names the file and line that triggered it" || bad "842-3 a finding names the file and line that triggered it"
grep -q '^      fix\. ' <<<"$(grep -A2 'APPLE-2.1-STAGING-BACKEND' <<<"$OUT")" && ok "842-4 the fix line still follows the finding" || bad "842-4 the fix line still follows the finding"
rm -rf "$D"
# Deadlines follow the stores the project ships to. Laws that bind every app stay.
DLF="$(mktemp)"
python3 - "$DLF" <<'PYT'
import datetime, json, sys
day = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=10)).strftime("%Y-%m-%d")
rows = [("A", "Apple App Store (Global)", "Apple rule"), ("G", "Google Play (Global)", "Play rule"), ("R", "Android (Brazil)", "Android rule"), ("E", "European Union", "EU law")]
out = [{"id": i, "jurisdiction": j, "law": law, "requirement": "r", "effective_date": "2026-01-01", "grace_period": "none", "mandatory_date": day, "enforcement_date": day, "affected_repository_sections": "docs/X.md", "priority": "high"} for i, j, law in rows]
with open(sys.argv[1], "w", encoding="utf-8") as f:
    json.dump({"deadlines": out}, f)
PYT
D="$(mk_android_bad)"; OUT="$(DEADLINES_FILE="$DLF" bash "$GUARD" "$D" 2>&1)"
grep -q 'Play rule' <<<"$OUT" && grep -q 'Android rule' <<<"$OUT" && grep -q 'EU law' <<<"$OUT" && ! grep -q 'Apple rule' <<<"$OUT" && grep -q '^1 deadline(s) for a store this project does not ship to' <<<"$OUT" && ok "842-5 an Android-only project sees no Apple store deadline and is told one was left out" || bad "842-5 an Android-only project sees no Apple store deadline and is told one was left out"
rm -rf "$D"
D="$(mk_ios_bad)"; OUT="$(DEADLINES_FILE="$DLF" bash "$GUARD" "$D" 2>&1)"
grep -q 'Apple rule' <<<"$OUT" && grep -q 'EU law' <<<"$OUT" && ! grep -q 'Play rule' <<<"$OUT" && ! grep -q 'Android rule' <<<"$OUT" && ok "842-6 an iOS-only project sees no Google Play or Android deadline" || bad "842-6 an iOS-only project sees no Google Play or Android deadline"
rm -rf "$D" "$DLF"

# ===== Issue 837. Unity, .NET MAUI, Tauri mobile and Kotlin Multiplatform. One bad and one clean project each. =====
BAD_SRC='"https://staging.example.com/api"'
GOOD_SRC='"https://api.realbackend.io" "https://realbackend.io/privacy-policy"'
mk_unity() {  # $1 is the string the source file carries
  local d; d="$(mktemp -d)"; mkdir -p "$d/ProjectSettings" "$d/Assets/Scripts"
  printf 'm_EditorVersion: 6000.0.30f1\n' > "$d/ProjectSettings/ProjectVersion.txt"
  printf 'public class Api { string[] u = { %s }; }\n' "$1" > "$d/Assets/Scripts/Api.cs"
  echo "$d"
}
mk_maui() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/Platforms/iOS" "$d/Platforms/Android" "$d/Services"
  printf '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFrameworks>net8.0-ios;net8.0-android</TargetFrameworks><UseMaui>true</UseMaui></PropertyGroup></Project>\n' > "$d/App.csproj"
  printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$d/Platforms/iOS/Info.plist"
  printf '<manifest></manifest>' > "$d/Platforms/Android/AndroidManifest.xml"
  printf 'public class Api { string[] u = { %s }; }\n' "$1" > "$d/Services/Api.cs"
  echo "$d"
}
mk_tauri() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/src-tauri/src" "$d/src-tauri/gen/apple/app.xcodeproj" "$d/src-tauri/gen/apple/app_iOS"
  printf '{"productName":"x","identifier":"io.realbackend.x"}' > "$d/src-tauri/tauri.conf.json"
  printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$d/src-tauri/gen/apple/app_iOS/Info.plist"
  printf 'pub fn urls() -> Vec<&'"'"'static str> { vec![%s] }\n' "$(printf '%s' "$1" | sed 's/" "/", "/')" > "$d/src-tauri/src/lib.rs"
  echo "$d"
}
mk_kmp() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/shared/src/commonMain/kotlin" "$d/iosApp/iosApp.xcodeproj" "$d/iosApp/iosApp"
  printf 'include(":shared")\n' > "$d/settings.gradle.kts"
  printf 'plugins { kotlin("multiplatform") }\n' > "$d/shared/build.gradle.kts"
  printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$d/iosApp/iosApp/Info.plist"
  printf 'val urls = listOf(%s)\n' "$(printf '%s' "$1" | sed 's/" "/", "/')" > "$d/shared/src/commonMain/kotlin/Api.kt"
  echo "$d"
}
f837() {  # name, builder, framework label, source path, submit command
  local D OUT RC
  D="$("$2" "$BAD_SRC")"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
  [ "$RC" -eq 2 ] && grep -q "^Frameworks\. .*$3=1" <<<"$OUT" && grep -q "file\. $4:1" <<<"$(grep -A1 'APPLE-2.1-STAGING-BACKEND' <<<"$OUT")" \
    && ok "837 $1 bad project is recognised, blocked, and the finding names $4" || bad "837 $1 bad project is recognised, blocked, and the finding names $4 (rc=$RC)"
  r3_hook "$5" "$D"; RC=$?
  [ "$RC" -eq 2 ] && ok "837 $1 submit command runs the scan" || bad "837 $1 submit command runs the scan (rc=$RC)"
  rm -rf "$D"
  D="$("$2" "$GOOD_SRC")"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
  [ "$RC" -eq 0 ] && grep -q '^CLEAR\. ' <<<"$OUT" && ! grep -q '^Apps\. ' <<<"$OUT" \
    && ok "837 $1 clean project is CLEAR and scanned as one app" || bad "837 $1 clean project is CLEAR and scanned as one app (rc=$RC)"
  r3_hook "$5" "$D"; RC=$?
  [ "$RC" -eq 0 ] && ok "837 $1 submit command passes on the clean project" || bad "837 $1 submit command passes on the clean project (rc=$RC)"
  rm -rf "$D"
}
f837 "Unity" mk_unity "Unity" "Assets/Scripts/Api.cs" "/Applications/Unity/Unity -batchmode -quit -buildTarget iOS -executeMethod Build.Run"
f837 "MAUI" mk_maui "MAUI" "Services/Api.cs" "dotnet publish -f net8.0-ios -c Release"
f837 "Tauri" mk_tauri "Tauri" "src-tauri/src/lib.rs" "cargo tauri ios build"
f837 "KMP" mk_kmp "KotlinMultiplatform" "shared/src/commonMain/kotlin/Api.kt" "xcodebuild -scheme iosApp archive"
# A Unity project has no Info.plist or Gradle file until it is exported, so the two checks that read them stay silent.
D="$(mk_unity "$GOOD_SRC")"; OUT="$(bash "$GUARD" "$D" 2>&1)"
! grep -qE 'APPLE-EXPORT-COMPLIANCE-MISSING|ANDROID-R8-OPTIMIZATION-MISSING' <<<"$OUT" && grep -q '^Unity\. ' <<<"$OUT" && ok "837 Unity is not blamed for files that exist only after export, and is told so" || bad "837 Unity is not blamed for files that exist only after export, and is told so"
r3_hook "Unity -batchmode -buildTarget StandaloneOSX -executeMethod Build.Run" "$D"; RC=$?
[ "$RC" -eq 0 ] && ok "837 a Unity desktop build is not a store submit" || bad "837 a Unity desktop build is not a store submit (rc=$RC)"
rm -rf "$D"
D="$(mk_maui "$BAD_SRC")"
r3_hook "dotnet build" "$D"; RC=$?
[ "$RC" -eq 0 ] && ok "837 a plain dotnet build is not a store submit" || bad "837 a plain dotnet build is not a store submit (rc=$RC)"
r3_hook "cargo tauri dev" "$D"; RC=$?
[ "$RC" -eq 0 ] && ok "837 tauri dev is not a store submit" || bad "837 tauri dev is not a store submit (rc=$RC)"
rm -rf "$D"

# ===== Second attack pass on this change. Each case failed before its fix. =====
# A finding with two conditions names the file that holds the more specific one.
D="$(mk_ios_clean)"
printf 'let plan = "monthly subscription"\n' > "$D/App/Aaa.swift"
printf 'let help = "call support to cancel"\n' > "$D/App/Zzz.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'file\. App/Zzz\.swift:1' <<<"$(grep -A1 'BOTH-SUBSCRIPTION-HARD-CANCEL' <<<"$OUT")" && ok "c2-1 a two-condition finding names the file of the specific condition" || bad "c2-1 a two-condition finding names the file of the specific condition"
# A broken privacy manifest is still reported now that findings are buffered.
printf '<plist><dict><key>NSPrivacyTracking</key><true/></dict></plist>' > "$D/App/PrivacyInfo.xcprivacy"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -qE '^  \[(CRITICAL|HIGH|MEDIUM)\] APPLE-[A-Z0-9.-]*(MANIFEST|TRACKING)' <<<"$OUT" && ok "c2-2 privacy manifest validator findings survive the buffering" || bad "c2-2 privacy manifest validator findings survive the buffering"
rm -rf "$D"
D="$(mk_maui "$BAD_SRC")"
r3_hook "dotnet publish --framework net8.0-maccatalyst --configuration Debug" "$D"; RC=$?
[ "$RC" -eq 0 ] && ok "c2-3 a Mac Catalyst publish is not an iOS or Android submit" || bad "c2-3 a Mac Catalyst publish is not an iOS or Android submit (rc=$RC)"
rm -rf "$D"

# ===== Third attack pass. Each case failed before its fix. =====
D="$(mk_maui "$BAD_SRC")"
r3_hook "dotnet publish --framework net8.0-ios --configuration Debug" "$D"; RC=$?
[ "$RC" -eq 0 ] && ok "c3-1 a Debug dotnet publish is not a store submit" || bad "c3-1 a Debug dotnet publish is not a store submit (rc=$RC)"
r3_hook "dotnet publish -c Debug -f net8.0-android && dotnet publish -f net8.0-ios -c Release" "$D"; RC=$?
[ "$RC" -eq 2 ] && ok "c3-2 a Release publish after a Debug one still runs the scan" || bad "c3-2 a Release publish after a Debug one still runs the scan (rc=$RC)"
rm -rf "$D"
# A cross-platform app with no native folder has had no store check, so it is never CLEAR.
D="$(mktemp -d)"
printf '{"dependencies":{"@capacitor/core":"^6.0.0"}}' > "$D/package.json"; printf 'export default {};' > "$D/capacitor.config.ts"; printf '<html></html>' > "$D/index.html"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q '^NOT CHECKED' <<<"$OUT" && grep -q 'npx cap add' <<<"$OUT" && ! grep -q '^CLEAR' <<<"$OUT" && ok "c3-3 a Capacitor app with no native folders is NOT CHECKED and told to add one" || bad "c3-3 a Capacitor app with no native folders is NOT CHECKED and told to add one (rc=$RC)"
r3_hook "npx cap build ios" "$D" "$D/err.txt"; RC=$?
[ "$RC" -eq 0 ] && grep -q 'NOT CHECKED' "$D/err.txt" && ok "c3-4 as a hook the Capacitor app is reported and not blocked" || bad "c3-4 as a hook the Capacitor app is reported and not blocked (rc=$RC)"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/lib"
printf 'name: x\ndependencies:\n  flutter:\n    sdk: flutter\n' > "$D/pubspec.yaml"; printf 'void main() {}\n' > "$D/lib/main.dart"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q '^NOT CHECKED' <<<"$OUT" && grep -q 'flutter create' <<<"$OUT" && ok "c3-5 a Flutter app with no platform folders is NOT CHECKED and told to create them" || bad "c3-5 a Flutter app with no platform folders is NOT CHECKED and told to create them (rc=$RC)"
rm -rf "$D"
D="$(mk_web_clean)"; OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && grep -q '^CLEAR' <<<"$OUT" && ok "c3-6 a plain web project still ends CLEAR" || bad "c3-6 a plain web project still ends CLEAR (rc=$RC)"
rm -rf "$D"

# ===== Fourth attack pass. Each case failed before its fix. =====
# A Flutter app with no platform folders next to a native app is its own root, so it cannot hide behind the sibling.
D="$(mktemp -d)"; mkdir -p "$D/apps/native/App.xcodeproj" "$D/apps/fl/lib" "$D/packages/util/lib"
N="$(mk_ios_clean)"; cp -R "$N/App" "$D/apps/native/"; rm -rf "$N"
printf 'name: fl\ndependencies:\n  flutter:\n    sdk: flutter\n' > "$D/apps/fl/pubspec.yaml"; printf 'void main() {}\n' > "$D/apps/fl/lib/main.dart"
printf 'name: util\n' > "$D/packages/util/pubspec.yaml"; printf 'int one() => 1;\n' > "$D/packages/util/lib/util.dart"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q 'apps/fl' <<<"$(grep '^NOT CHECKED' <<<"$OUT")" && ! grep -q 'packages/util' <<<"$(grep '^NOT CHECKED' <<<"$OUT")" && ! grep -q '^CLEAR' <<<"$OUT" && ok "c4-1 a Flutter app with no platform folders beside a native app stops CLEAR" || bad "c4-1 a Flutter app with no platform folders beside a native app stops CLEAR (rc=$RC)"
rm -rf "$D/apps/fl"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && grep -q '^CLEAR' <<<"$OUT" && ok "c4-2 a plain Dart package beside a native app does not stop CLEAR" || bad "c4-2 a plain Dart package beside a native app does not stop CLEAR (rc=$RC)"
rm -rf "$D"

# Harness payloads (2.0.0). Codex, Gemini CLI, Cursor, Copilot CLI and OpenCode each send the shell command
# in their own shape. Each must reach the scan on the jq and python3 tiers, and a non-shell tool must stay silent.
D="$(mk_ios_bad)"
NOJQ="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil python3 xmllint dirname basename date env; do p="$([ "$b" = python3 ] && pyenv which python3 2>/dev/null || command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$NOJQ/$b"; done
harness_payload() { python3 -c '
import json, sys
kind, cmd, cwd = sys.argv[1], sys.argv[2], sys.argv[3]
shapes = {
  "codex": {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": cwd},
  "gemini": {"hook_event_name": "BeforeTool", "tool_name": "run_shell_command", "tool_input": {"command": cmd}, "cwd": cwd},
  "cursor": {"hook_event_name": "beforeShellExecution", "command": cmd, "cwd": cwd},
  "antigravity": {"hookEventName": "PreToolUse", "toolCall": {"id": "toolu_01", "name": "run_command", "args": {"CommandLine": cmd}}, "cwd": cwd, "workspacePaths": [cwd]},
  "copilot-str": {"toolName": "bash", "toolArgs": json.dumps({"command": cmd}), "cwd": cwd},
  "copilot-obj": {"toolName": "bash", "toolArgs": {"command": cmd}, "cwd": cwd},
  "grok": {"hookEventName": "PreToolUse", "toolName": "run_terminal_command", "toolInput": {"command": cmd}, "cwd": cwd},
  "grok-cmd": {"hookEventName": "PreToolUse", "toolName": "run_terminal_cmd", "toolInput": {"command": cmd}, "cwd": cwd},
  "grok-monitor": {"hookEventName": "PreToolUse", "toolName": "monitor", "toolInput": {"command": cmd}, "cwd": cwd},
  "grok-bash": {"hookEventName": "PreToolUse", "toolName": "bash", "toolInput": {"command": cmd}, "cwd": cwd},
  "grok-readfile": {"hookEventName": "PreToolUse", "toolName": "read_file", "toolInput": {"command": cmd, "path": "x"}, "cwd": cwd},
  "droid": {"hook_event_name": "PreToolUse", "tool_name": "Execute", "tool_input": {"command": cmd}, "cwd": cwd},
  "auggie": {"hook_event_name": "PreToolUse", "tool_name": "launch-process", "tool_input": {"command": cmd}, "workspace_roots": [cwd]},
  "windsurf": {"agent_action_name": "pre_run_command", "tool_info": {"command_line": cmd, "cwd": cwd}},
  "vscode": {"hook_event_name": "PreToolUse", "tool_name": "runInTerminal", "tool_input": {"command": cmd}, "cwd": cwd},
  "kiro": {"hook_event_name": "preToolUse", "tool_name": "execute_bash", "tool_input": {"command": cmd}, "cwd": cwd},
  "antigravity-read": {"hookEventName": "PreToolUse", "toolCall": {"id": "toolu_02", "name": "read_file", "args": {"CommandLine": cmd, "Path": "x"}}, "cwd": cwd, "workspacePaths": [cwd]},
  "goose": {"hook_event_name": "PreToolUse", "tool_name": "shell", "tool_input": {"command": cmd}, "working_dir": cwd},
  "grok-read": {"hookEventName": "PreToolUse", "toolName": "Read", "toolInput": {"command": cmd, "path": "x"}, "cwd": cwd},
  "windsurf-read": {"agent_action_name": "pre_read_code", "tool_info": {"file_path": cmd, "cwd": cwd}},
  "opencode": {"tool_name": "bash", "tool_input": {"command": cmd}, "cwd": cwd},
  "write": {"tool_name": "Write", "tool_input": {"command": cmd, "file_path": "x"}, "cwd": cwd},
  "gemini-write": {"tool_name": "write_file", "tool_input": {"command": cmd}, "cwd": cwd},
  "copilot-edit": {"toolName": "edit", "toolArgs": json.dumps({"command": cmd}), "cwd": cwd},
}
print(json.dumps(shapes[kind]))' "$1" "$2" "$3"; }
SUB="fastlane deliver"
for tier in "$PATH" "$NOJQ"; do
  tn="${tier##*/}"; [ "$tier" = "$PATH" ] && tn=jq
  for kind in codex gemini cursor copilot-str copilot-obj opencode grok grok-cmd grok-monitor grok-bash droid auggie windsurf vscode kiro goose; do
    RC="$( cd /tmp && harness_payload "$kind" "$SUB" "$D" | env -u CLAUDE_PROJECT_DIR PATH="$tier" bash "$GUARD" >/dev/null 2>&1; echo $? )"
    [ "$RC" = "2" ] && ok "h-$kind blocks a submit command and scans the payload cwd (tier=$tn)" || bad "h-$kind blocks a submit command and scans the payload cwd (tier=$tn rc=$RC)"
  done
  for kind in write gemini-write copilot-edit grok-read grok-readfile windsurf-read antigravity-read; do
    OUT="$( cd /tmp && harness_payload "$kind" "$SUB" "$D" | env -u CLAUDE_PROJECT_DIR PATH="$tier" bash "$GUARD" 2>&1 )"; RC=$?
    [ "$RC" = "0" ] && [ -z "$OUT" ] && ok "h-$kind a non-shell tool stays silent (tier=$tn)" || bad "h-$kind a non-shell tool stays silent (tier=$tn rc=$RC)"
  done
  OUT="$( cd /tmp && harness_payload antigravity "$SUB" "$D" | env -u CLAUDE_PROJECT_DIR PATH="$tier" bash "$GUARD" 2>/dev/null )"; RC=$?
  [ "$RC" = "0" ] && grep -q '^{"decision":"deny",' <<<"$OUT" && ok "h-antigravity denies a submit on exit 0 and scans the payload cwd (tier=$tn)" || bad "h-antigravity denies a submit on exit 0 and scans the payload cwd (tier=$tn rc=$RC)"
  RC="$( cd /tmp && harness_payload codex "ls -la" "$D" | env -u CLAUDE_PROJECT_DIR PATH="$tier" bash "$GUARD" >/dev/null 2>&1; echo $? )"
  [ "$RC" = "0" ] && ok "h-ordinary an ordinary command stays silent (tier=$tn)" || bad "h-ordinary an ordinary command stays silent (tier=$tn rc=$RC)"
done
# CLAUDE_PROJECT_DIR still wins over the payload cwd, so Claude Code behaves exactly as before.
CLEAN="$(mk_ios_clean)"
RC="$( harness_payload codex "$SUB" "$D" | CLAUDE_PROJECT_DIR="$CLEAN" bash "$GUARD" >/dev/null 2>&1; echo $? )"
[ "$RC" = "0" ] && ok "h-precedence CLAUDE_PROJECT_DIR wins over the payload cwd" || bad "h-precedence CLAUDE_PROJECT_DIR wins over the payload cwd (rc=$RC)"
# A payload cwd that is not a directory falls back to the working directory.
RC="$( cd "$CLEAN" && harness_payload codex "$SUB" "/nonexistent/x" | env -u CLAUDE_PROJECT_DIR bash "$GUARD" >/dev/null 2>&1; echo $? )"
[ "$RC" = "0" ] && ok "h-badcwd a missing payload cwd falls back to the working directory" || bad "h-badcwd a missing payload cwd falls back to the working directory (rc=$RC)"
rm -rf "$CLEAN" "$NOJQ"
# fastlane global options before the action or lane must not hide a submission.
for c in "fastlane --verbose deliver" "fastlane --env production deliver" "bundle exec fastlane --verbose pilot" "fastlane --capture_output ios release" "fastlane -v upload_to_testflight"; do
  RC="$(hook_rc "$c" "$D")"
  [ "$RC" = "2" ] && ok "fl-opt blocks. $c" || bad "fl-opt blocks. $c (rc=$RC)"
done
for c in "fastlane --version" "fastlane --help" "fastlane --env production tests"; do
  RC="$(hook_rc "$c" "$D")"
  [ "$RC" = "0" ] && ok "fl-opt silent. $c" || bad "fl-opt silent. $c (rc=$RC)"
done
rm -rf "$D"

# ===== Rule precision round (October 2026 review). each case failed on the guard before its fix =====
rr_run() { OUT="$(bash "$GUARD" "$1" 2>&1)"; RC=$?; }
# Here-string, not a pipe. grep -q stops at the first hit, and under pipefail the writer then dies of SIGPIPE, so a hit is reported as a miss.
rr_has() { grep -q -e "$1" <<<"$OUT"; }
rr_hook() {  # $1 command, $2 project dir. sets OUT (stdout and stderr) and RC
  OUT="$(python3 -c 'import json,sys; print(json.dumps({"tool_name":"Bash","tool_input":{"command":sys.argv[1]}}))' "$1" | CLAUDE_PROJECT_DIR="$2" bash "$GUARD" 2>&1)"; RC=$?
}
mk_rr_ios() {  # $1 Info.plist dict body, $2 Swift source
  local d; d="$(mktemp -d)"; mkdir -p "$d/App"
  printf '<plist><dict>%s<key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' "$1" > "$d/App/Info.plist"
  printf '%s' "$PLIST_EMPTY" > "$d/App/PrivacyInfo.xcprivacy"
  printf '%s\nlet policy = "https://realbackend.io/privacy-policy"\n' "$2" > "$d/App/X.swift"
  echo "$d"
}

# A02 a usage-description key or a deletion call that exists only in a comment satisfies nothing
D="$(mk_rr_ios '' 'import AVFoundation
// NSCameraUsageDescription is set later
let dev = AVCaptureDevice.default(for: .video)')"
rr_run "$D"
rr_has 'APPLE-5.1.1-MISSING-USAGE-DESCRIPTION' && [ "$RC" -eq 2 ] && ok "rr-A02-1 a camera key named only in a Swift comment still raises the finding" || bad "rr-A02-1 a camera key named only in a Swift comment still raises the finding (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'class A { func signIn() {} }
// deleteAccount comes in the next release
/* func deleteUser() {} */')"
rr_run "$D"
rr_has 'APPLE-5.1.1-NO-ACCOUNT-DELETION' && ok "rr-A02-2 a deletion call that exists only in comments raises the finding" || bad "rr-A02-2 a deletion call that exists only in comments raises the finding (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'import AVFoundation
class A { func signIn() {} }
let dev = AVCaptureDevice.default(for: .video)
let endpoint = "https://api.realbackend.io/v1/deleteAccount" // removes the user')"
mkdir -p "$D/App.xcodeproj"; printf 'INFOPLIST_KEY_NSCameraUsageDescription = "Scan receipts";\n' > "$D/App.xcodeproj/project.pbxproj"
rr_run "$D"
! rr_has 'MISSING-USAGE-DESCRIPTION' && ! rr_has 'NO-ACCOUNT-DELETION' && ok "rr-A02-3 a build-setting key and a deletion URL before a trailing comment stay clean" || bad "rr-A02-3 a build-setting key and a deletion URL before a trailing comment stay clean (rc=$RC)"
rm -rf "$D"
D="$(mk_ios_clean)"; rr_run "$D"
! rr_has 'MISSING-USAGE-DESCRIPTION' && ! rr_has 'NO-ACCOUNT-DELETION' && [ "$RC" -eq 0 ] && ok "rr-A02-4 the clean iOS fixture stays clean" || bad "rr-A02-4 the clean iOS fixture stays clean (rc=$RC)"
rm -rf "$D"
# Deletion flows named the way apps name screens and routes, not only deleteAccount.
D="$(mk_rr_ios '' 'class Session { func signIn() {} func removeAccount() async {} }
struct DeleteAccountView: View { var body: some View { Button("Delete Account", role: .destructive) {} } }')"
rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "rr-A02-10 a DeleteAccountView counts as account deletion" || bad "rr-A02-10 a DeleteAccountView counts as account deletion (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'class A { func signIn() {} }
let page = AccountDeletionWebview(url: "https://example.org/account-deletion")')"
rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "rr-A02-11 an AccountDeletionWebview counts as account deletion" || bad "rr-A02-11 an AccountDeletionWebview counts as account deletion (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'class A { func signIn() {} func removeAccount() {} }
// struct DeleteAccountView comes later')"
rr_run "$D"
rr_has 'APPLE-5.1.1-NO-ACCOUNT-DELETION' && ok "rr-A02-12 removeAccount alone and a commented DeleteAccountView still raise the finding" || bad "rr-A02-12 removeAccount alone and a commented DeleteAccountView still raise the finding (rc=$RC)"
rm -rf "$D"
# The new deletion names also reach the weak-deletion check, so a mailto or deactivate flow is still reported.
D="$(mk_rr_ios '' 'class A { func signIn() {} }
struct DeleteAccountView: View { var body: some View { Link("Email us", destination: URL(string: "mailto:support@example.com")!) } }')"
rr_run "$D"
rr_has 'APPLE-ACCOUNT-DELETION-WEAK' && ! rr_has 'NO-ACCOUNT-DELETION' && ok "rr-A02-13 a DeleteAccountView that only opens a mailto is a weak deletion" || bad "rr-A02-13 a DeleteAccountView that only opens a mailto is a weak deletion (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'class A { func signIn() {} }
func requestAccountDeletion() { api.post("/me/deactivate") }')"
rr_run "$D"
rr_has 'APPLE-ACCOUNT-DELETION-WEAK' && ok "rr-A02-14 an account deletion request that only deactivates is a weak deletion" || bad "rr-A02-14 an account deletion request that only deactivates is a weak deletion (rc=$RC)"
rm -rf "$D"
# Every spelling DEL_FLOW_RE accepts, one at a time.
D="$(mk_rr_ios '' 'class A { func signIn() {} }
func delete_user() {}')"; rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "rr-A02-15 func delete_user() {} counts as account deletion" || bad "rr-A02-15 func delete_user() {} counts as account deletion (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'class A { func signIn() {} }
struct DeleteUserView {}')"; rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "rr-A02-16 struct DeleteUserView {} counts as account deletion" || bad "rr-A02-16 struct DeleteUserView {} counts as account deletion (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'class A { func signIn() {} }
func deleteMyAccount() {}')"; rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "rr-A02-17 func deleteMyAccount() {} counts as account deletion" || bad "rr-A02-17 func deleteMyAccount() {} counts as account deletion (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'class A { func signIn() {} }
func delete_my_account() {}')"; rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "rr-A02-18 func delete_my_account() {} counts as account deletion" || bad "rr-A02-18 func delete_my_account() {} counts as account deletion (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'class A { func signIn() {} }
let p = "/account-deletion"')"; rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "rr-A02-19 let p = /account-deletion counts as account deletion" || bad "rr-A02-19 let p = /account-deletion counts as account deletion (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'class A { func signIn() {} }
let e = "account_deletion"')"; rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "rr-A02-20 let e = account_deletion counts as account deletion" || bad "rr-A02-20 let e = account_deletion counts as account deletion (rc=$RC)"
rm -rf "$D"

# A02b a purpose string that exists only in InfoPlist.strings satisfies nothing, Apple reads Info.plist (ITMS-90683)
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
mkdir -p "$D/App/en.lproj"; printf '"NSCameraUsageDescription" = "Scan receipts";\n' > "$D/App/en.lproj/InfoPlist.strings"
rr_run "$D"
rr_has 'APPLE-5.1.1-MISSING-USAGE-DESCRIPTION' && [ "$RC" -eq 2 ] && ok "rr-A02-5 a camera key only in InfoPlist.strings still raises the finding" || bad "rr-A02-5 a camera key only in InfoPlist.strings still raises the finding (rc=$RC)"
rm -rf "$D"

# A02c a permission API named in a comment counts, as in 1.0.0. the system photo picker needs no permission
D="$(mk_rr_ios '' 'class A {}
// TODO maybe use AVCaptureDevice and CLLocationManager later
/* CNContactStore() */')"
rr_run "$D"
rr_has 'MISSING-USAGE-DESCRIPTION' && ok "rr-A02-6 a permission API named only in comments still counts, as in 1.0.0" || bad "rr-A02-6 a permission API named only in comments still counts, as in 1.0.0 (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'import PhotosUI
let picker = PHPickerViewController(configuration: PHPickerConfiguration())')"
rr_run "$D"
! rr_has 'Photos used without' && ok "rr-A02-7 PHPickerViewController alone needs no photo library purpose string" || bad "rr-A02-7 PHPickerViewController alone needs no photo library purpose string (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'import Photos
PHPhotoLibrary.requestAuthorization { _ in }')"
rr_run "$D"
rr_has 'Photos used without' && ok "rr-A02-8 PHPhotoLibrary access still needs the photo library purpose string" || bad "rr-A02-8 PHPhotoLibrary access still needs the photo library purpose string (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video) // camera for receipts')"
rr_run "$D"
rr_has 'Camera used without' && [ "$RC" -eq 2 ] && ok "rr-A02-9 a real camera call with a trailing comment still blocks" || bad "rr-A02-9 a real camera call with a trailing comment still blocks (rc=$RC)"
rm -rf "$D"

# A13 ATT needs both halves, the purpose string and the authorization call, and names the missing one
D="$(mk_rr_ios '<key>NSUserTrackingUsageDescription</key><string>Measure ads</string>' 'import AppsFlyerLib
let af = AppsFlyerLib.shared()')"
rr_run "$D"
rr_has 'APPLE-5.1.2-MISSING-ATT' && rr_has 'requestTrackingAuthorization call' && ! rr_has 'NSUserTrackingUsageDescription in Info.plist' && ok "rr-A13-1 a purpose string without the request call is flagged and the call is named" || bad "rr-A13-1 a purpose string without the request call is flagged and the call is named"
rm -rf "$D"
D="$(mk_rr_ios '' 'import AppsFlyerLib
import AppTrackingTransparency
// NSUserTrackingUsageDescription
ATTrackingManager.requestTrackingAuthorization { _ in }')"
rr_run "$D"
rr_has 'APPLE-5.1.2-MISSING-ATT' && rr_has 'NSUserTrackingUsageDescription in Info.plist' && ! rr_has 'requestTrackingAuthorization call' && ok "rr-A13-2 the request call without a purpose string is flagged and the key is named" || bad "rr-A13-2 the request call without a purpose string is flagged and the key is named"
rm -rf "$D"
D="$(mk_rr_ios '<key>NSUserTrackingUsageDescription</key><string>Measure ads</string>' 'import AppsFlyerLib
import AppTrackingTransparency
ATTrackingManager.requestTrackingAuthorization { _ in AppsFlyerLib.shared().start() }')"
rr_run "$D"
! rr_has 'APPLE-5.1.2-MISSING-ATT' && ok "rr-A13-3 both halves present stays clean" || bad "rr-A13-3 both halves present stays clean"
rm -rf "$D"

# A10 a vendored privacy manifest is the SDK's, never the app's own
D="$(mk_rr_ios '' 'let d = UserDefaults.standard')"
rm -f "$D/App/PrivacyInfo.xcprivacy"
mkdir -p "$D/Pods/SomeSDK" "$D/.build/checkouts/Lib/Sources" "$D/node_modules/x/ios" "$D/ios/.symlinks/plugins/p/ios"
for v in Pods/SomeSDK .build/checkouts/Lib/Sources node_modules/x/ios ios/.symlinks/plugins/p/ios; do printf '%s' "$PLIST_EMPTY" > "$D/$v/PrivacyInfo.xcprivacy"; done
rr_run "$D"
rr_has 'APPLE-PRIVACY-MANIFEST-MISSING' && ok "rr-A10-1 vendored manifests alone do not count as the app manifest" || bad "rr-A10-1 vendored manifests alone do not count as the app manifest (rc=$RC)"
printf '%s' "$PLIST_EMPTY" > "$D/App/PrivacyInfo.xcprivacy"
rr_run "$D"
! rr_has 'APPLE-PRIVACY-MANIFEST-MISSING' && ok "rr-A10-2 an app manifest beside vendored ones stays clean" || bad "rr-A10-2 an app manifest beside vendored ones stays clean"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/ios/Runner" "$D/ios/.symlinks/plugins/permission_handler/ios" "$D/lib"
printf 'name: t\ndependencies:\n  permission_handler: ^11.0.0\n' > "$D/pubspec.yaml"
printf "import 'package:permission_handler/permission_handler.dart';\nvoid main(){}\n" > "$D/lib/main.dart"
printf '<plist><dict></dict></plist>' > "$D/ios/Runner/Info.plist"
printf '%s' "$PLIST_EMPTY" > "$D/ios/.symlinks/plugins/permission_handler/ios/PrivacyInfo.xcprivacy"
rr_run "$D"
rr_has 'FLUTTER-PRIVACY-MANIFEST-MISSING' && ok "rr-A10-3 a Flutter plugin manifest under .symlinks is not the app manifest" || bad "rr-A10-3 a Flutter plugin manifest under .symlinks is not the app manifest"
rm -rf "$D"

# A12 framework IAP plugins need a restore call too, and their own restore APIs count
mk_rr_flutter_iap() {  # $1 Dart body
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/Runner" "$d/lib"
  printf 'name: t\ndependencies:\n  purchases_flutter: ^8.0.0\n' > "$d/pubspec.yaml"
  printf "import 'package:purchases_flutter/purchases_flutter.dart';\n%s\n" "$1" > "$d/lib/main.dart"
  printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$d/ios/Runner/Info.plist"
  printf '%s' "$PLIST_EMPTY" > "$d/ios/Runner/PrivacyInfo.xcprivacy"
  echo "$d"
}
D="$(mk_rr_flutter_iap 'void buy() { Purchases.purchasePackage(p); }')"; rr_run "$D"
rr_has 'APPLE-RESTORE-PURCHASES-MISSING' && ok "rr-A12-1 RevenueCat purchases without restore are flagged" || bad "rr-A12-1 RevenueCat purchases without restore are flagged"
rm -rf "$D"
D="$(mk_rr_flutter_iap 'void buy() { Purchases.purchasePackage(p); }
void restore() { Purchases.restorePurchases(); }')"; rr_run "$D"
! rr_has 'APPLE-RESTORE-PURCHASES-MISSING' && ok "rr-A12-2 Purchases.restorePurchases counts as restore" || bad "rr-A12-2 Purchases.restorePurchases counts as restore"
rm -rf "$D"
mk_rr_unity_iap() {  # $1 C# body
  local d; d="$(mktemp -d)"; mkdir -p "$d/ProjectSettings" "$d/Assets"
  printf 'm_EditorVersion: 2022.3.1f1\n' > "$d/ProjectSettings/ProjectVersion.txt"
  printf 'using UnityEngine.Purchasing;\nclass Shop { %s }\n' "$1" > "$d/Assets/Shop.cs"
  echo "$d"
}
D="$(mk_rr_unity_iap 'void Buy() { controller.InitiatePurchase("gems"); }')"; rr_run "$D"
rr_has 'APPLE-RESTORE-PURCHASES-MISSING' && ok "rr-A12-3 Unity IAP without restore is flagged" || bad "rr-A12-3 Unity IAP without restore is flagged"
rm -rf "$D"
D="$(mk_rr_unity_iap 'void Restore() { apple.RestoreTransactions(r => {}); }')"; rr_run "$D"
! rr_has 'APPLE-RESTORE-PURCHASES-MISSING' && ok "rr-A12-4 Unity RestoreTransactions counts as restore" || bad "rr-A12-4 Unity RestoreTransactions counts as restore"
rm -rf "$D"

# A09 an Android-only build command never meets a native Apple finding, an iOS command still does
D="$(mktemp -d)"; mkdir -p "$D/ios/Runner" "$D/android/app/src/main" "$D/lib"
printf 'name: t\n' > "$D/pubspec.yaml"; printf 'void main(){}\n' > "$D/lib/main.dart"
printf '<plist><dict></dict></plist>' > "$D/ios/Runner/Info.plist"
printf 'import AVFoundation\nlet dev = AVCaptureDevice.default(for: .video)\n' > "$D/ios/Runner/Cam.swift"
printf '<manifest xmlns:android="http://schemas.android.com/apk/res/android"></manifest>' > "$D/android/app/src/main/AndroidManifest.xml"
rr_hook "flutter build appbundle --release" "$D"
! rr_has 'APPLE-5.1.1-MISSING-USAGE-DESCRIPTION' && ! rr_has 'APPLE-EXPORT-COMPLIANCE' && ok "rr-A09-1 an Android-only build skips the native Apple checks" || bad "rr-A09-1 an Android-only build skips the native Apple checks (rc=$RC)"
for c in "./gradlew bundleRelease" "flutter build ipa"; do
  rr_hook "$c" "$D"
  case "$c" in
    *ipa) rr_has 'APPLE-5.1.1-MISSING-USAGE-DESCRIPTION' && [ "$RC" -eq 2 ] && ok "rr-A09-2 an iOS build still raises the Apple finding" || bad "rr-A09-2 an iOS build still raises the Apple finding (rc=$RC)" ;;
    *) ! rr_has 'APPLE-5.1.1-MISSING-USAGE-DESCRIPTION' && ok "rr-A09-3 a Gradle release bundle skips the native Apple checks" || bad "rr-A09-3 a Gradle release bundle skips the native Apple checks (rc=$RC)" ;;
  esac
done
rr_run "$D"
rr_has 'APPLE-5.1.1-MISSING-USAGE-DESCRIPTION' && ok "rr-A09-4 a standalone scan still covers both stores" || bad "rr-A09-4 a standalone scan still covers both stores"
rm -rf "$D"

# A24 an unusable mktemp falls back to a random name made without it, so the scan still runs
# macOS mktemp ignores an unusable TMPDIR, so a PATH shim stands in. one fails, one hands back a path that cannot be written.
D="$(mk_ios_clean)"; SHIMS="$(mktemp -d)"; mkdir -p "$SHIMS/fail" "$SHIMS/bad"
printf '#!/bin/sh\nexit 1\n' > "$SHIMS/fail/mktemp"
printf '#!/bin/sh\necho /nonexistent/ascg-tmp/buffer\n' > "$SHIMS/bad/mktemp"
chmod +x "$SHIMS/fail/mktemp" "$SHIMS/bad/mktemp"
for s in fail bad; do
  OUT="$(PATH="$SHIMS/$s:$PATH" bash "$GUARD" "$D" 2>&1)"; RC=$?
  [ "$RC" -eq 0 ] && ! rr_has 'NOT CHECKED' && rr_has '^CLEAR' && ok "rr-A24-1 an unusable mktemp falls back to a random name and still scans (mktemp $s)" || bad "rr-A24-1 an unusable mktemp falls back to a random name and still scans (mktemp $s rc=$RC)"
  ERR="$(python3 -c 'import json; print(json.dumps({"tool_name":"Bash","tool_input":{"command":"xcrun altool --upload-app -f a.ipa"}}))' | PATH="$SHIMS/$s:$PATH" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  ! grep -q 'NOT CHECKED' <<<"$ERR" && grep -q 'App Store Compliance Guard' <<<"$ERR" && ok "rr-A24-2 as a hook an unusable mktemp still scans through a random name (mktemp $s)" || bad "rr-A24-2 as a hook an unusable mktemp still scans through a random name (mktemp $s rc=$RC)"
done
rm -rf "$D" "$SHIMS"

# 2471 macOS bare mktemp ignores TMPDIR, so every buffer must come from a random template.
# The shim logs each call, fails a bare one, and fails a template outside the allowed folder.
mk_2471_shim() {  # $1 shim dir, $2 log, $3 allowed prefix
  printf '#!/bin/sh\nprintf "%%s\\n" "$*" >> "%s"\n[ "$#" -eq 0 ] && exit 1\nfor a; do t="$a"; done\ncase "$t" in "%s"/*) exec "%s" "$@" ;; esac\nexit 1\n' "$2" "$3" "$(command -v mktemp)" > "$1/mktemp"
  chmod +x "$1/mktemp"
}
J2471="$(python3 -c 'import json; print(json.dumps({"tool_name":"Bash","tool_input":{"command":"xcrun altool --upload-app -f a.ipa"}}))')"
D="$(mk_ios_bad)"; SHIMS="$(mktemp -d)"; SHIMS="$(cd "$SHIMS" && pwd -P)"; TD="$(mktemp -d)"; TD="$(cd "$TD" && pwd -P)"; LOG="$SHIMS/calls.log"; : > "$LOG"
mk_2471_shim "$SHIMS" "$LOG" "$TD"
# Where sandbox-exec works, writes outside TMPDIR are refused for real, as in the sandbox from the issue. The shim log folder stays writable.
SBX=""; SBP="(version 1)(allow default)(deny file-write* (subpath \"/private/tmp\") (subpath \"/private/var/folders\"))(allow file-write* (subpath \"$TD\") (subpath \"$SHIMS\"))"
command -v sandbox-exec >/dev/null 2>&1 && sandbox-exec -p "$SBP" /usr/bin/true 2>/dev/null && SBX=1
if [ -n "$SBX" ]; then
  ERR="$(printf '%s' "$J2471" | sandbox-exec -p "$SBP" env PATH="$SHIMS:$PATH" TMPDIR="$TD" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
else
  ERR="$(printf '%s' "$J2471" | PATH="$SHIMS:$PATH" TMPDIR="$TD" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
fi
[ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ERR" && ! grep -q 'NOT CHECKED' <<<"$ERR" && ok "2471-1 with writes allowed only in TMPDIR a critical finding still blocks the hook${SBX:+ (sandboxed)}" || bad "2471-1 with writes allowed only in TMPDIR a critical finding still blocks the hook${SBX:+ (sandboxed)} (rc=$RC)"
[ -s "$LOG" ] && ! grep -qvE "^-d $TD/ascg\.XXXXXX$" "$LOG" && ok "2471-2 the private folder is made from a random template in TMPDIR, nothing outside it" || bad "2471-2 the private folder is made from a random template in TMPDIR, nothing outside it (calls. $(tr '\n' '|' < "$LOG"))"
grep -q "^-d $TD/ascg\." "$LOG" && [ -z "$(ls -A "$TD")" ] && ok "2471-3 the buffers made in TMPDIR are removed after the scan" || bad "2471-3 the buffers made in TMPDIR are removed after the scan ($(ls -A "$TD" | tr '\n' ' '))"
rm -rf "$SHIMS" "$TD"
# A TMPDIR that does not exist falls back to a random template in /tmp, never a fixed name.
SHIMS="$(mktemp -d)"; LOG="$SHIMS/calls.log"; : > "$LOG"; mk_2471_shim "$SHIMS" "$LOG" "/tmp"
ERR="$(printf '%s' "$J2471" | PATH="$SHIMS:$PATH" TMPDIR="/nonexistent/ascg-2471" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ERR" && grep -qx -- '-d /tmp/ascg\.XXXXXX' "$LOG" && ! grep -qx '' "$LOG" && ok "2471-4 a missing TMPDIR falls back to a random template in /tmp and still blocks" || bad "2471-4 a missing TMPDIR falls back to a random template in /tmp and still blocks (rc=$RC calls. $(tr '\n' '|' < "$LOG"))"
rm -rf "$D" "$SHIMS"
# With no mktemp on PATH at all, a critical finding still blocks. The buffers come from random names made with noclobber.
D="$(mk_ios_bad)"; NOMK="$(mk_shim_path mktemp '#!/bin/sh' jq)"; rm -f "$NOMK/mktemp"; ln -s "$(command -v mkdir)" "$NOMK/mkdir"; ln -s "$(pyenv which python3 2>/dev/null || command -v python3)" "$NOMK/python3"
TD="$(mktemp -d)"
ERR="$(printf '%s' "$J2471" | PATH="$NOMK" TMPDIR="$TD" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ERR" && ! grep -q 'NOT CHECKED' <<<"$ERR" && [ -z "$(ls -A "$TD")" ] && ok "2471-5 with no mktemp on PATH a critical finding still blocks the hook" || bad "2471-5 with no mktemp on PATH a critical finding still blocks the hook (rc=$RC err=${ERR:0:100})"
rm -rf "$NOMK" "$TD"
# A mktemp that hands back a link to a folder is refused, and the folder the link points at is never written.
SHIMS="$(mktemp -d)"; SHIMS="$(cd "$SHIMS" && pwd -P)"; TD="$(mktemp -d)"; TGT="$SHIMS/target"; mkdir "$TGT"; printf 'untouched\n' > "$TGT/marker"
printf '#!/bin/sh\nf="%s/link.$$"\nln -s "%s" "$f" && echo "$f"\n' "$TD" "$TGT" > "$SHIMS/mktemp"; chmod +x "$SHIMS/mktemp"
ERR="$(printf '%s' "$J2471" | PATH="$SHIMS:$PATH" TMPDIR="$TD" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ERR" && [ "$(ls -A "$TGT")" = marker ] && [ "$(cat "$TGT/marker")" = untouched ] && ok "2471-6 a mktemp result that is a link is refused and its target is never written" || bad "2471-6 a mktemp result that is a link is refused and its target is never written (rc=$RC target=$(ls -A "$TGT" | tr '\n' ' '))"
rm -rf "$D" "$SHIMS" "$TD"
# A bare mktemp on macOS used the per-user temp folder. With TMPDIR unset, empty or stale and /tmp refused, that folder still works.
P2471T='(version 1)(allow default)(deny file-write* (subpath "/private/tmp"))'
if command -v sandbox-exec >/dev/null 2>&1 && sandbox-exec -p "$P2471T" /usr/bin/true 2>/dev/null; then
  D="$(mk_ios_bad)"
  for v in unset empty stale; do
    case "$v" in
      unset) ERR="$(printf '%s' "$J2471" | sandbox-exec -p "$P2471T" /usr/bin/env -u TMPDIR CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$? ;;
      empty) ERR="$(printf '%s' "$J2471" | sandbox-exec -p "$P2471T" /usr/bin/env TMPDIR= CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$? ;;
      stale) ERR="$(printf '%s' "$J2471" | sandbox-exec -p "$P2471T" /usr/bin/env TMPDIR=/nonexistent/ascg-2471 CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$? ;;
    esac
    [ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ERR" && ! grep -q 'NOT CHECKED' <<<"$ERR" && ok "2471-7 with TMPDIR $v and /tmp refused the per-user temp folder still holds the scan" || bad "2471-7 with TMPDIR $v and /tmp refused the per-user temp folder still holds the scan (rc=$RC err=${ERR:0:100})"
  done
  # With every temp folder refused the message names each folder once.
  P2471N='(version 1)(allow default)(deny file-write* (subpath "/private/tmp") (subpath "/private/var/folders"))'
  ERR="$(printf '%s' "$J2471" | sandbox-exec -p "$P2471N" /usr/bin/env -u TMPDIR CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  [ "$RC" -eq 0 ] && grep -q 'NOT CHECKED. The guard could not create its scan buffer in /.* or /tmp, so nothing was scanned' <<<"$ERR" && ! grep -q '/tmp or /tmp' <<<"$ERR" && ok "2471-8 the NOT CHECKED message names each folder it tried once" || bad "2471-8 the NOT CHECKED message names each folder it tried once (rc=$RC err=${ERR:0:160})"
  rm -rf "$D"
fi
# The no-mktemp fallback makes a new private folder with mkdir, so a name planted in advance is never opened.
GSRC="${GUARD#bash }"; FNF2471="$(mktemp -d)/fns.sh"; sed -n '/^ascg_dir_ok() {/p; /^ascg_mkdir() {/,/^}/p' "$GSRC" > "$FNF2471"
TD="$(mktemp -d)"; TD="$(cd "$TD" && pwd -P)"; VD="$(mktemp -d)"; printf 'precious\n' > "$VD/marker"
BIN2471="$(mktemp -d)"; for b in mkdir rm; do ln -s "$(command -v "$b")" "$BIN2471/$b"; done; BASH2471="$(command -v bash)"
OUT="$(PATH="$BIN2471" ASCG_TMP="$TD" ASCG_SYSTMP="" FNF="$FNF2471" VD="$VD" "$BASH2471" -c '. "$FNF"
  RANDOM=11; for i in 1 2 3 4 5; do /bin/ln -s "$VD" "$ASCG_TMP/ascg.$RANDOM$RANDOM.$$.d"; done
  RANDOM=11; ascg_mkdir >/dev/null; echo "$ASCG_DIR"' 2>/dev/null)"
P2471P="$OUT"; M2471="$(ls -ld "$P2471P" 2>/dev/null | cut -c1-10)"
[ "$(ls -A "$VD")" = marker ] && [ "$(cat "$VD/marker")" = precious ] && [ -n "$OUT" ] && [ -d "$P2471P" ] && [ ! -L "$P2471P" ] && [ "$M2471" = drwx------ ] && ok "2471-9 planted links at the fallback names are never opened and the new folder is private" || bad "2471-9 planted links at the fallback names are never opened and the new folder is private (out=$OUT mode=$M2471 victim=$(ls -A "$VD" | tr '\n' ' '))"
[ -n "$OUT" ] && [ -d "$P2471P" ] && [ ! -L "$P2471P" ] && rm -rf "$P2471P"
# A planted link to a FIFO would block a plain open. The fallback never opens it.
FF2471="$(mktemp -d)"; mkfifo "$FF2471/ff"
PATH="$BIN2471" ASCG_TMP="$TD" ASCG_SYSTMP="" FNF="$FNF2471" FF="$FF2471/ff" "$BASH2471" -c '. "$FNF"
  RANDOM=13; /bin/ln -s "$FF" "$ASCG_TMP/ascg.$RANDOM$RANDOM.$$.d"
  RANDOM=13; ascg_mkdir >/dev/null; f="$ASCG_DIR"; [ -n "$f" ] && /bin/rm -rf "$f" && echo returned > "$FF.done"' >/dev/null 2>&1 & P2471F=$!
n=0; while kill -0 "$P2471F" 2>/dev/null && [ "$n" -lt 50 ]; do sleep 0.1; n=$((n+1)); done
if kill -0 "$P2471F" 2>/dev/null; then kill "$P2471F" 2>/dev/null; pkill -P "$P2471F" 2>/dev/null; bad "2471-10 a planted link to a FIFO does not hang the fallback"; else wait "$P2471F" 2>/dev/null; [ -s "$FF2471/ff.done" ] && ok "2471-10 a planted link to a FIFO does not hang the fallback" || bad "2471-10 a planted link to a FIFO does not hang the fallback (no buffer returned)"; fi
rm -rf "$TD" "$VD" "$BIN2471" "$FF2471" "$(dirname "$FNF2471")"
# A watcher plants a link at every sibling name of any new buffer file it sees in /tmp. The file the links point at must stay untouched.
D="$(mk_ios_bad)"; RV="$(mktemp -d)"; printf 'precious\n' > "$RV/victim"
for v in unset tmp; do
  : > "$RV/planted"; : > "$RV/start"; rm -f "$RV/stop"
  ( end=$((SECONDS+60)); while [ "$SECONDS" -lt "$end" ] && [ ! -e "$RV/stop" ]; do
      for f in /tmp/ascg.*; do
        [ -f "$f" ] && [ ! -L "$f" ] && [ "$f" -nt "$RV/start" ] || continue
        for x in blob code impl ship js jscfg login manifest; do
          sib="$f.$x"
          if [ ! -e "$sib" ] && [ ! -L "$sib" ] && ln -s "$RV/victim" "$sib" 2>/dev/null; then echo "$sib" >> "$RV/planted"; fi
        done
      done
    done ) & W2471=$!
  if [ "$v" = unset ]; then
    ERR="$(printf '%s' "$J2471" | env -u TMPDIR CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  else
    ERR="$(printf '%s' "$J2471" | TMPDIR=/tmp CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  fi
  : > "$RV/stop"; wait "$W2471" 2>/dev/null
  [ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ERR" && [ "$(cat "$RV/victim")" = precious ] && ok "2471-11 a link planted at a buffer sibling name in /tmp is never written (TMPDIR $v)" || bad "2471-11 a link planted at a buffer sibling name in /tmp is never written (TMPDIR $v rc=$RC planted=$(grep -c '' "$RV/planted") victim=$(head -c 40 "$RV/victim" | tr '\n' ' '))"
  while IFS= read -r l; do [ -L "$l" ] && rm -f "$l"; done < "$RV/planted"
  printf 'precious\n' > "$RV/victim"
done
rm -rf "$D" "$RV"
# Every buffer the guard writes sits in one folder of mode 700, and that folder is gone after exit.
D="$(mk_ios_bad)"; TD="$(mktemp -d)"; TD="$(cd "$TD" && pwd -P)"; SN="$(mktemp -d)"
( while [ ! -e "$SN/stop" ]; do
    for e in "$TD"/*; do
      [ -e "$e" ] || [ -L "$e" ] || continue
      m2471="$(ls -ld "$e" 2>/dev/null | cut -c1-10)"; [ -n "$m2471" ] || continue
      printf 'TOP %s %s\n' "$m2471" "${e##*/}" >> "$SN/snap"
      [ -d "$e" ] && [ ! -L "$e" ] && ls -A "$e" 2>/dev/null | sed 's/^/IN /' >> "$SN/snap"
    done
  done ) & W2471=$!
ERR="$(printf '%s' "$J2471" | TMPDIR="$TD" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
: > "$SN/stop"; wait "$W2471" 2>/dev/null
NTOP="$(grep '^TOP ' "$SN/snap" 2>/dev/null | awk '{print $3}' | sort -u | grep -c '')"
NBAD="$(grep '^TOP ' "$SN/snap" 2>/dev/null | awk '$2 != "drwx------"' | grep -c '')"
[ "$RC" -eq 2 ] && [ "$NTOP" -eq 1 ] && [ "$NBAD" -eq 0 ] && grep -qx 'IN list' "$SN/snap" && grep -qx 'IN list.ship' "$SN/snap" && [ -z "$(ls -A "$TD")" ] && ok "2471-12 every buffer sits in one mode 700 folder that is gone after exit" || bad "2471-12 every buffer sits in one mode 700 folder that is gone after exit (rc=$RC top=$NTOP notprivate=$NBAD left=$(ls -A "$TD" | tr '\n' ' '))"
rm -rf "$D" "$TD" "$SN"
# A TMPDIR path of about 1008 bytes. macOS has no room for the buffers there and moves on, Linux uses it. Either way the hook blocks and nothing is left.
D="$(mk_ios_bad)"; LT0="$(mktemp -d)"; LT0="$(cd "$LT0" && pwd -P)"; LT="$LT0"
while [ "${#LT}" -lt 1008 ]; do LT="$LT/."; done
ERR="$(printf '%s' "$J2471" | TMPDIR="$LT" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ERR" && ! grep -q 'NOT CHECKED' <<<"$ERR" && [ -z "$(ls -A "$LT0")" ] && ok "2471-13 a TMPDIR path of ${#LT} bytes still blocks and leaves nothing behind" || bad "2471-13 a TMPDIR path of ${#LT} bytes still blocks and leaves nothing behind (rc=$RC left=$(ls -A "$LT0" | tr '\n' ' ') err=${ERR:0:100})"
rm -rf "$LT0"
# A mktemp that prints a shorter spelling of the folder it made, as GNU mktemp does for a long TMPDIR. The guard owns that folder, so nothing is left.
D23="$(mk_ios_bad)"; SH2471S="$(mktemp -d)"; LT0="$(mktemp -d)"; LT0="$(cd "$LT0" && pwd -P)"; LT="$LT0/./././."
printf '#!/bin/sh\nn=$#; i=0; for a; do i=$((i+1)); if [ "$i" -eq "$n" ]; then t="$(printf %%s "$a" | sed -e :x -e "s#/\\\\./#/#" -e tx)"; else set -- "$@" "$a"; fi; shift; done\nexec /usr/bin/mktemp "$@" "$t"\n' > "$SH2471S/mktemp"; chmod +x "$SH2471S/mktemp"
ERR="$(printf '%s' "$J2471" | PATH="$SH2471S:$PATH" TMPDIR="$LT" CLAUDE_PROJECT_DIR="$D23" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ERR" && ! grep -q 'NOT CHECKED' <<<"$ERR" && [ -z "$(ls -A "$LT0")" ] && ok "2471-23 a folder mktemp names with a shorter spelling is still removed at exit" || bad "2471-23 a folder mktemp names with a shorter spelling is still removed at exit (rc=$RC left=$(ls -A "$LT0" | tr '\n' ' '))"
rm -rf "$D23" "$SH2471S" "$LT0"
# A mktemp that hands back an existing folder outside the one asked for. The guard must not use, chmod or remove it.
SHIMS="$(mktemp -d)"; TD="$(mktemp -d)"; OF="$(mktemp -d)"; OF="$(cd "$OF" && pwd -P)"; chmod 755 "$OF"; printf 'keep\n' > "$OF/marker"
printf '#!/bin/sh\necho "%s"\n' "$OF" > "$SHIMS/mktemp"; chmod +x "$SHIMS/mktemp"
ERR="$(printf '%s' "$J2471" | PATH="$SHIMS:$PATH" TMPDIR="$TD" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
OFM="$(ls -ld "$OF" 2>/dev/null | cut -c1-10)"
[ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ERR" && [ "$OFM" = drwxr-xr-x ] && [ "$(ls -A "$OF")" = marker ] && [ "$(cat "$OF/marker")" = keep ] && [ -z "$(ls -A "$TD")" ] && ok "2471-14 a mktemp result outside the folder asked for is never used, changed or removed" || bad "2471-14 a mktemp result outside the folder asked for is never used, changed or removed (rc=$RC mode=$OFM contents=$(ls -A "$OF" 2>/dev/null | tr '\n' ' '))"
rm -rf "$D" "$SHIMS" "$TD" "$OF"
# A chmod on PATH that prints to stdout must not change the folder the guard picks. The hook still blocks and leaves nothing behind.
D="$(mk_ios_bad)"; SHIMS="$(mktemp -d)"; TD="$(mktemp -d)"
printf '#!/bin/sh\necho chmod-noise\nexec "%s" "$@"\n' "$(command -v chmod)" > "$SHIMS/chmod"; chmod +x "$SHIMS/chmod"
ERR="$(printf '%s' "$J2471" | PATH="$SHIMS:$PATH" TMPDIR="$TD" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ERR" && ! grep -q 'NOT CHECKED' <<<"$ERR" && [ -z "$(ls -A "$TD")" ] && ok "2471-15 a chmod that prints to stdout does not change the folder, and the hook still blocks" || bad "2471-15 a chmod that prints to stdout does not change the folder, and the hook still blocks (rc=$RC left=$(ls -A "$TD" | tr '\n' ' ') err=${ERR:0:100})"
rm -rf "$SHIMS" "$TD"
# A FIFO or a link already at the probe name is refused without being opened, so nothing hangs and nothing is written.
FNF2471="$(mktemp -d)/fns.sh"; sed -n '/^ascg_dir_ok() {/p' "${GUARD#bash }" > "$FNF2471"; BASH2471="$(command -v bash)"
PD="$(mktemp -d)"; mkfifo "$PD/ascg-probe.test"
FNF="$FNF2471" PD="$PD" "$BASH2471" -c '. "$FNF"; if ascg_dir_ok "$PD"; then echo accepted; else echo refused; fi > "$PD.rc"' >/dev/null 2>&1 & P2471F=$!
n=0; while kill -0 "$P2471F" 2>/dev/null && [ "$n" -lt 50 ]; do sleep 0.1; n=$((n+1)); done
if kill -0 "$P2471F" 2>/dev/null; then kill "$P2471F" 2>/dev/null; pkill -P "$P2471F" 2>/dev/null; bad "2471-16 a FIFO at the probe name is refused without hanging"
else wait "$P2471F" 2>/dev/null; [ "$(cat "$PD.rc" 2>/dev/null)" = refused ] && [ -p "$PD/ascg-probe.test" ] && ok "2471-16 a FIFO at the probe name is refused without hanging" || bad "2471-16 a FIFO at the probe name is refused without hanging (got $(cat "$PD.rc" 2>/dev/null))"; fi
QD="$(mktemp -d)"; QT="$(mktemp -d)/target"; printf 'keep\n' > "$QT"; ln -s "$QT" "$QD/ascg-probe.test"
R2471="$(FNF="$FNF2471" QD="$QD" "$BASH2471" -c '. "$FNF"; if ascg_dir_ok "$QD"; then echo accepted; else echo refused; fi' 2>/dev/null)"
[ "$R2471" = refused ] && [ "$(cat "$QT")" = keep ] && [ -L "$QD/ascg-probe.test" ] && ok "2471-16 a link at the probe name is refused and its target is not written" || bad "2471-16 a link at the probe name is refused and its target is not written (got $R2471 target=$(cat "$QT" | tr '\n' ' '))"
rm -rf "$PD" "$PD.rc" "$QD" "$(dirname "$QT")" "$(dirname "$FNF2471")"
# A mktemp that hands back a folder that was already there is not used, changed or removed.
SHIMS="$(mktemp -d)"; TD="$(mktemp -d)"; TD="$(cd "$TD" && pwd -P)"; mkdir "$TD/ascg.keep"; chmod 755 "$TD/ascg.keep"; printf 'keep\n' > "$TD/ascg.keep/marker"
printf '#!/bin/sh\necho "%s/ascg.keep"\n' "$TD" > "$SHIMS/mktemp"; chmod +x "$SHIMS/mktemp"
ERR="$(printf '%s' "$J2471" | PATH="$SHIMS:$PATH" TMPDIR="$TD" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
KM="$(ls -ld "$TD/ascg.keep" 2>/dev/null | cut -c1-10)"
[ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ERR" && [ "$KM" = drwxr-xr-x ] && [ "$(ls -A "$TD/ascg.keep")" = marker ] && [ "$(cat "$TD/ascg.keep/marker")" = keep ] && [ "$(ls -A "$TD")" = ascg.keep ] && ok "2471-17 a folder that was already there is not used, changed or removed" || bad "2471-17 a folder that was already there is not used, changed or removed (rc=$RC mode=$KM in=$(ls -A "$TD" | tr '\n' ' '))"
rm -rf "$D" "$SHIMS" "$TD"
# A TMPDIR with a newline is ignored. Its first line names an existing ascg.victim folder, which must survive untouched while the hook still blocks.
D="$(mk_ios_bad)"; NB="$(mktemp -d)"; NB="$(cd "$NB" && pwd -P)"; mkdir "$NB/ascg.victim" "$NB/ascg.victim"$'\n'"scratch"; printf 'sentinel\n' > "$NB/ascg.victim/s"
ERR="$(printf '%s' "$J2471" | TMPDIR="$NB/ascg.victim"$'\n'"scratch" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ERR" && [ "$(ls -A "$NB/ascg.victim")" = s ] && [ "$(cat "$NB/ascg.victim/s")" = sentinel ] && [ -z "$(ls -A "$NB/ascg.victim"$'\n'"scratch")" ] && ok "2471-18 a TMPDIR with a newline never touches the folder on its first line, and the hook still blocks" || bad "2471-18 a TMPDIR with a newline never touches the folder on its first line, and the hook still blocks (rc=$RC victim=$(ls -A "$NB/ascg.victim" 2>/dev/null | tr '\n' ' ') err=${ERR:0:100})"
rm -rf "$NB"
# The same with nothing at the first line, while the full path exists. The hook blocks and nothing is left behind.
NB="$(mktemp -d)"; NB="$(cd "$NB" && pwd -P)"; mkdir "$NB/missing"$'\n'"scratch"
ERR="$(printf '%s' "$J2471" | TMPDIR="$NB/missing"$'\n'"scratch" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ERR" && ! grep -q 'NOT CHECKED' <<<"$ERR" && [ ! -e "$NB/missing" ] && [ -z "$(ls -A "$NB/missing"$'\n'"scratch")" ] && ok "2471-19 a TMPDIR with a newline and nothing at its first line still blocks and leaves nothing behind" || bad "2471-19 a TMPDIR with a newline and nothing at its first line still blocks and leaves nothing behind (rc=$RC left=$(ls -A "$NB" | tr '\n' ' ') err=${ERR:0:100})"
rm -rf "$NB"
# With globbing switched off from outside, a folder that was already there is still not used, changed or removed.
SHIMS="$(mktemp -d)"; TD="$(mktemp -d)"; TD="$(cd "$TD" && pwd -P)"; mkdir "$TD/ascg.keep"; chmod 755 "$TD/ascg.keep"; printf 'keep\n' > "$TD/ascg.keep/marker"
printf '#!/bin/sh\necho "%s/ascg.keep"\n' "$TD" > "$SHIMS/mktemp"; chmod +x "$SHIMS/mktemp"
ERR="$(printf '%s' "$J2471" | env SHELLOPTS=noglob PATH="$SHIMS:$PATH" TMPDIR="$TD" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
KM="$(ls -ld "$TD/ascg.keep" 2>/dev/null | cut -c1-10)"
[ "$RC" -eq 2 ] && [ "$KM" = drwxr-xr-x ] && [ "$(ls -A "$TD/ascg.keep")" = marker ] && [ "$(cat "$TD/ascg.keep/marker")" = keep ] && [ "$(ls -A "$TD")" = ascg.keep ] && ok "2471-20 with globbing off a folder that was already there is not used, changed or removed" || bad "2471-20 with globbing off a folder that was already there is not used, changed or removed (rc=$RC mode=$KM in=$(ls -A "$TD" | tr '\n' ' '))"
# A TMPDIR that is a link to a folder holding an empty ascg.keep. That folder is not used, changed or removed.
SH2471L="$(mktemp -d)"; TR="$(mktemp -d)"; TR="$(cd "$TR" && pwd -P)"; mkdir "$TR/real" "$TR/real/ascg.keep"; chmod 755 "$TR/real/ascg.keep"; ln -s "$TR/real" "$TR/link"
printf '#!/bin/sh\necho "%s/ascg.keep"\n' "$TR/link" > "$SH2471L/mktemp"; chmod +x "$SH2471L/mktemp"
ERR="$(printf '%s' "$J2471" | PATH="$SH2471L:$PATH" TMPDIR="$TR/link" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
KM="$(ls -ld "$TR/real/ascg.keep" 2>/dev/null | cut -c1-10)"
[ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ERR" && [ "$KM" = drwxr-xr-x ] && [ -z "$(ls -A "$TR/real/ascg.keep")" ] && [ "$(ls -A "$TR/real")" = ascg.keep ] && ok "2471-21 a linked TMPDIR does not hide a folder that was already there" || bad "2471-21 a linked TMPDIR does not hide a folder that was already there (rc=$RC mode=$KM in=$(ls -A "$TR/real" | tr '\n' ' '))"
rm -rf "$SH2471L" "$TR"
# The same with TMPDIR unset, for an empty folder already in /tmp, which is a link on macOS.
K="/tmp/ascg.t2471u.$$"
if mkdir "$K" 2>/dev/null; then
  chmod 755 "$K"; SH2471L="$(mktemp -d)"; printf '#!/bin/sh\necho "%s"\n' "$K" > "$SH2471L/mktemp"; chmod +x "$SH2471L/mktemp"
  ERR="$(printf '%s' "$J2471" | env -u TMPDIR PATH="$SH2471L:$PATH" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
  KM="$(ls -ld "$K" 2>/dev/null | cut -c1-10)"
  [ "$RC" -eq 2 ] && grep -q 'MISSING-USAGE-DESCRIPTION' <<<"$ERR" && [ "$KM" = drwxr-xr-x ] && [ -z "$(ls -A "$K")" ] && ok "2471-22 with TMPDIR unset a folder already in /tmp is not used, changed or removed" || bad "2471-22 with TMPDIR unset a folder already in /tmp is not used, changed or removed (rc=$RC mode=$KM)"
  rm -rf "$K" "$SH2471L"
else
  ok "2471-22 skipped, /tmp is not writable here"
fi
rm -rf "$D" "$SHIMS" "$TD"

# A11 a managed Expo app has its app config checked, and a critical config finding blocks
mk_rr_expo() {  # $1 package.json, $2 app.json
  local d; d="$(mktemp -d)"
  printf '%s' "$1" > "$d/package.json"; printf '%s' "$2" > "$d/app.json"
  echo "$d"
}
D="$(mk_rr_expo '{"dependencies":{"expo":"51.0.0"}}' '{"expo":{"name":"x","android":{"permissions":["ACCESS_BACKGROUND_LOCATION"]}}}')"
rr_hook "eas submit -p android" "$D"
[ "$RC" -eq 2 ] && rr_has 'GOOGLE-PERM-BACKGROUND-LOCATION' && ok "rr-A11-1 background location in the Expo config blocks an Android submit" || bad "rr-A11-1 background location in the Expo config blocks an Android submit (rc=$RC)"
rr_hook "eas submit -p ios" "$D"
[ "$RC" -eq 0 ] && ! rr_has 'GOOGLE-PERM-BACKGROUND-LOCATION' && rr_has 'NOT CHECKED' && ok "rr-A11-2 an iOS-only submit skips the Android config check" || bad "rr-A11-2 an iOS-only submit skips the Android config check (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_expo '{"dependencies":{"expo":"51.0.0","expo-camera":"15.0.0"}}' '{"expo":{"name":"x","android":{"permissions":["android.permission.READ_SMS"]}}}')"
rr_run "$D"
[ "$RC" -eq 2 ] && rr_has 'GOOGLE-PERM-SMS-CALLLOG' && rr_has 'Camera module in the Expo app' && ok "rr-A11-3 a standalone scan reads the Expo config, SMS blocks and the camera string is named" || bad "rr-A11-3 a standalone scan reads the Expo config, SMS blocks and the camera string is named (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_expo '{"dependencies":{"expo":"51.0.0","expo-camera":"15.0.0","@react-native-async-storage/async-storage":"1.0.0"}}' '{"expo":{"name":"x","plugins":[["expo-camera",{"cameraPermission":"Scan receipts to log expenses"}]],"ios":{"privacyManifests":{"NSPrivacyAccessedAPITypes":[]}},"android":{"blockedPermissions":["android.permission.ACCESS_BACKGROUND_LOCATION","android.permission.READ_SMS"]}}}')"
rr_hook "eas submit -p android" "$D"
[ "$RC" -eq 0 ] && rr_has 'critical=0 high=0 medium=0' && rr_has 'NOT CHECKED' && ok "rr-A11-4 a clean Expo config with blockedPermissions stays clean and NOT CHECKED" || bad "rr-A11-4 a clean Expo config with blockedPermissions stays clean and NOT CHECKED (rc=$RC)"
rm -rf "$D"

# FP1 a commit or PR message is text, a real submit beside it is not
D="$(mk_ios_bad)"
for c in 'git commit -m "docs: mention eas build"' "git commit -am 'note the fastlane deliver lane'" 'gh pr create --title "Ship" --body "run eas submit -p ios after merge"' 'git tag -a v1 -m "eas submit done"'; do
  rr_hook "$c" "$D"
  [ "$RC" -eq 0 ] && [ -z "$OUT" ] && ok "rr-FP1 a message stays silent. $c" || bad "rr-FP1 a message stays silent. $c (rc=$RC bytes=${#OUT})"
done
for c in 'git commit -m x && eas submit -p ios' 'git commit -m "$(eas submit -p ios)"'; do
  rr_hook "$c" "$D"
  [ "$RC" -eq 2 ] && ok "rr-FP1 a real submit beside a message blocks. $c" || bad "rr-FP1 a real submit beside a message blocks. $c (rc=$RC)"
done
rm -rf "$D"

# ===== Review cases (October 2026). each case failed on the guard before its fix =====
FL="fast""lane"
cx_payload() {  # $1 json shape, $2 command, $3 cwd, $4 tool name. prints one payload
  python3 -c '
import json, sys
kind, cmd, cwd, tool = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
shapes = {
  "bash": {"tool_name": tool, "tool_input": {"command": cmd}, "cwd": cwd},
  "cursor": {"hook_event_name": "beforeShellExecution", "command": cmd, "cwd": cwd},
  "antigravity": {"hookEventName": "PreToolUse", "toolCall": {"id": "toolu_01", "name": "run_command", "args": {"CommandLine": cmd}}, "cwd": cwd, "workspacePaths": [cwd]},
  "copilot-str": {"toolName": "bash", "toolArgs": json.dumps({"command": cmd}), "cwd": cwd},
}
print(json.dumps(shapes[kind]))' "$1" "$2" "$3" "${4:-Bash}"
}
CX_NOTOOLS="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head tail mktemp cat rm printf wc sort uniq cut plutil xmllint dirname basename date env ls; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$CX_NOTOOLS/$b"; done

# CX1 a commit message exemption covers only the git segment, never a later command's arguments
D="$(mk_ios_bad)"
rr_hook "git commit -m safe; bash -c 'eval \"\$1\"' -m '$FL deliver'" "$D"
[ "$RC" -eq 2 ] && ok "cx1-1 a -m argument of a later bash -c segment is not blanked as a message" || bad "cx1-1 a -m argument of a later bash -c segment is not blanked as a message (rc=$RC)"
rr_hook "git commit -m \"wip; $FL deliver | later\" -m 'and && eas submit'" "$D"
[ "$RC" -eq 0 ] && [ -z "$OUT" ] && ok "cx1-2 separators inside a quoted commit message stay text" || bad "cx1-2 separators inside a quoted commit message stay text (rc=$RC bytes=${#OUT})"
rm -rf "$D"

# CX2 a compound command is classified per segment. any Apple upload keeps the Apple checks
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
for c in "./gradlew bundleRelease && $FL deliver" "$FL deliver && echo bundleRelease" "$FL pilot; ./gradlew assembleRelease"; do
  rr_hook "$c" "$D"
  [ "$RC" -eq 2 ] && rr_has 'MISSING-USAGE-DESCRIPTION' && ! rr_has 'Command targets Android only' && ok "cx2 Apple checks stay on. $c" || bad "cx2 Apple checks stay on. $c (rc=$RC)"
done
rr_hook "./gradlew bundleRelease" "$D"
rr_has 'Command targets Android only' && ok "cx2 a plain Android build stays Android only" || bad "cx2 a plain Android build stays Android only (rc=$RC)"
# An Apple upload is never Android, and an Android word inside another tool's argument is not a gradle task or flag
for c in "$FL deliver output_path:bundleRelease" "$FL pilot upload ipa:app-bundleRelease.ipa" "$FL upload_to_testflight build:assembleRelease" "$FL --verbose deliver notes:run-android" "$FL deliver --platform android" "$FL testflight -p android"; do
  rr_hook "$c" "$D"
  [ "$RC" -eq 2 ] && rr_has 'MISSING-USAGE-DESCRIPTION' && ! rr_has 'Command targets Android only' && ok "cx2b an Apple upload keeps the Apple checks. $c" || bad "cx2b an Apple upload keeps the Apple checks. $c (rc=$RC)"
done
for c in "./gradlew :app:bundleRelease" "./gradlew clean app:assembleRelease --stacktrace" "flutter build appbundle --release"; do
  rr_hook "$c" "$D"
  rr_has 'Command targets Android only' && ok "cx2b a real Android task stays Android only. $c" || bad "cx2b a real Android task stays Android only. $c (rc=$RC)"
done
rm -rf "$D"

# CX14 the platform flag forms 1.0.0 knew are Android only, the forms it did not know keep the Apple checks, as in 1.0.0
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
for c in "eas submit --platform android" "eas build --platform  android --profile production"; do
  rr_hook "$c" "$D"
  [ "$RC" -eq 0 ] && rr_has 'Command targets Android only' && ok "cx14 Android only. $c" || bad "cx14 Android only. $c (rc=$RC)"
done
for c in "eas build -p android" "eas submit --platform=android" "eas build -p=android"; do
  rr_hook "$c" "$D"
  ! rr_has 'Command targets Android only' && rr_has 'NSCameraUsageDescription' && ok "cx14 the Apple checks still run, as in 1.0.0. $c" || bad "cx14 the Apple checks still run, as in 1.0.0. $c (rc=$RC)"
done
for c in "eas build -p ios" "eas build -p all" "eas submit --platform=android && eas submit --platform=ios"; do
  rr_hook "$c" "$D"
  [ "$RC" -eq 2 ] && ! rr_has 'Command targets Android only' && ok "cx14 not Android only. $c" || bad "cx14 not Android only. $c (rc=$RC)"
done
rm -rf "$D"

# CX3 a comment marker inside a string is not a comment. the code after it still counts
D="$(mk_rr_ios '' 'import AVFoundation
let help = """
/* Start a comment using this marker
"""
let camera = AVCaptureDevice.default(for: .video)')"
rr_run "$D"
rr_has 'Camera used without NSCameraUsageDescription' && [ "$RC" -eq 2 ] && ok "cx3-1 /* inside a Swift multiline string does not hide the camera call" || bad "cx3-1 /* inside a Swift multiline string does not hide the camera call (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'import CoreLocation
let a = "x /* y", b = 1
let m = CLLocationManager()
let c = "z */ w"')"
mkdir -p "$D/Web"; printf 'const t = `\n/* not a comment\n`;\nconst cam = "AVCaptureDevice";\n' > "$D/Web/t.ts"
rr_run "$D"
rr_has 'Location used without' && rr_has 'Camera used without NSCameraUsageDescription' && ok "cx3-2 /* inside a one-line string and a template literal keeps the code" || bad "cx3-2 /* inside a one-line string and a template literal keeps the code (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'class A { func signIn() {} }
let x = 1 /* deleteAccount */
let y = "a" + "b" // deleteUser')"
rr_run "$D"
rr_has 'APPLE-5.1.1-NO-ACCOUNT-DELETION' && ok "cx3-3 a mid-line block comment still satisfies nothing" || bad "cx3-3 a mid-line block comment still satisfies nothing (rc=$RC)"
rm -rf "$D"

# CX3b a /* inside a Swift raw string #"..."#, a multiline raw string, or any number of # is text, not a comment
for src in 'let s = #"/* not a comment"#' 'let s = #"say "hi" /* not a comment"#' 'let s = #"\"/* not a comment"#' 'let s = ##"a "# /* not a comment"##' 'let s = #"""
/* not a comment
"""#' 'let s = ##"""
"""# /* still inside
"""##' 'let s = #"/*"#; let t = #"*/"#'; do
  D="$(mk_rr_ios '' "import AVFoundation
$src
let camera = AVCaptureDevice.default(for: .video)")"
  rr_run "$D"
  rr_has 'Camera used without NSCameraUsageDescription' && [ "$RC" -eq 2 ] && ok "cx3b raw string keeps the camera call. ${src%%$'\n'*}" || bad "cx3b raw string keeps the camera call. ${src%%$'\n'*} (rc=$RC)"
  rm -rf "$D"
done
D="$(mk_rr_ios '' 'import AVFoundation
/* AVCaptureDevice */')"
rr_run "$D"
rr_has 'Camera used without' && ok "cx3b a block comment naming AVCaptureDevice counts, as in 1.0.0" || bad "cx3b a block comment naming AVCaptureDevice counts, as in 1.0.0 (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'import AVFoundation
let s = #"raw"# /* AVCaptureDevice.default(for: .video) */')"
rr_run "$D"
rr_has 'Camera used without' && ok "cx3b a mid-line block comment counts as a trigger, as in 1.0.0" || bad "cx3b a mid-line block comment counts as a trigger, as in 1.0.0 (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'class A { func signIn() {} }
let s = #"\"# // deleteAccount')"
rr_run "$D"
rr_has 'APPLE-5.1.1-NO-ACCOUNT-DELETION' && ok "cx3b a backslash in a raw string does not turn a trailing comment into code" || bad "cx3b a backslash in a raw string does not turn a trailing comment into code (rc=$RC)"
rm -rf "$D"

# CX4 a translation or config file never satisfies an implementation check
D="$(mk_rr_ios '' 'class A { func signIn() {} }')"
mkdir -p "$D/App/en.lproj"; printf '/* TODO: deleteAccount */\n"title" = "deleteUser";\n' > "$D/App/en.lproj/InfoPlist.strings"
printf '{"deleteAccount": "soon"}\n' > "$D/App/flags.json"
rr_run "$D"
rr_has 'APPLE-5.1.1-NO-ACCOUNT-DELETION' && [ "$RC" -eq 2 ] && ok "cx4-1 deleteAccount in InfoPlist.strings or a json config satisfies nothing" || bad "cx4-1 deleteAccount in InfoPlist.strings or a json config satisfies nothing (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'class A { func signIn() {} }')"
mkdir -p "$D/www"; printf '<html><!-- deleteAccount --><script>function deleteAccount(){ api.del() }</script></html>\n' > "$D/www/index.html"
rr_run "$D"
! rr_has 'APPLE-5.1.1-NO-ACCOUNT-DELETION' && ok "cx4-2 a real deletion function in inline HTML script still counts" || bad "cx4-2 a real deletion function in inline HTML script still counts (rc=$RC)"
rm -rf "$D"

# CX11 Cursor beforeShellExecution always gets permission JSON on stdout, the report on stderr
CLEAN="$(mk_ios_clean)"; D="$(mk_ios_bad)"; EMPTY="$(mktemp -d)"
ERRF="$(mktemp)"
OUTJ="$( cd /tmp && cx_payload cursor "$FL deliver" "$CLEAN" | env -u CLAUDE_PROJECT_DIR bash "$GUARD" 2>"$ERRF" )"; RC=$?
printf '%s' "$OUTJ" | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("permission")=="allow" else 1)' && [ "$RC" -eq 0 ] && grep -q 'CLEAR' "$ERRF" && ok "cx11-1 an allowed Cursor submit prints permission allow JSON" || bad "cx11-1 an allowed Cursor submit prints permission allow JSON (rc=$RC out=${OUTJ:0:60})"
OUTJ="$( cd /tmp && cx_payload cursor "$FL deliver" "$D" | env -u CLAUDE_PROJECT_DIR bash "$GUARD" 2>"$ERRF" )"; RC=$?
printf '%s' "$OUTJ" | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("permission")=="deny" and d.get("user_message") and d.get("agent_message") else 1)' && [ "$RC" -eq 2 ] && grep -q 'BLOCKED' "$ERRF" && ok "cx11-2 a blocked Cursor submit prints permission deny JSON and exits 2" || bad "cx11-2 a blocked Cursor submit prints permission deny JSON and exits 2 (rc=$RC out=${OUTJ:0:60})"
OUTJ="$( cd /tmp && cx_payload cursor "$FL deliver" "$EMPTY" | env -u CLAUDE_PROJECT_DIR bash "$GUARD" 2>"$ERRF" )"; RC=$?
printf '%s' "$OUTJ" | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("permission")=="allow" else 1)' && [ "$RC" -eq 0 ] && grep -q 'NOT CHECKED' "$ERRF" && ok "cx11-3 a NOT CHECKED Cursor submit still prints valid JSON" || bad "cx11-3 a NOT CHECKED Cursor submit still prints valid JSON (rc=$RC out=${OUTJ:0:60})"
OUTJ="$( cd /tmp && cx_payload cursor "$FL deliver" "$CLEAN" | env CLAUDE_PROJECT_DIR="$CLEAN" PATH="$CX_NOTOOLS" bash "$GUARD" 2>"$ERRF" )"; RC=$?
[ "$OUTJ" = '{"permission":"allow"}' ] && [ "$RC" -eq 0 ] && ok "cx11-4 the no-tools tier also answers Cursor with JSON" || bad "cx11-4 the no-tools tier also answers Cursor with JSON (rc=$RC out=${OUTJ:0:60})"
# CX11b Antigravity PreToolUse always gets decision JSON on stdout, the report on stderr
OUTJ="$( cd /tmp && cx_payload antigravity "$FL deliver" "$CLEAN" | env -u CLAUDE_PROJECT_DIR bash "$GUARD" 2>"$ERRF" )"; RC=$?
printf '%s' "$OUTJ" | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("decision")=="allow" else 1)' && [ "$RC" -eq 0 ] && grep -q 'CLEAR' "$ERRF" && ok "cx11b-1 an allowed Antigravity submit prints decision allow JSON" || bad "cx11b-1 an allowed Antigravity submit prints decision allow JSON (rc=$RC out=${OUTJ:0:60})"
OUTJ="$( cd /tmp && cx_payload antigravity "$FL deliver" "$D" | env -u CLAUDE_PROJECT_DIR bash "$GUARD" 2>"$ERRF" )"; RC=$?
printf '%s' "$OUTJ" | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("decision")=="deny" and d.get("reason") else 1)' && [ "$RC" -eq 0 ] && grep -q 'BLOCKED' "$ERRF" && ok "cx11b-2 a blocked Antigravity submit prints decision deny JSON and exits 0" || bad "cx11b-2 a blocked Antigravity submit prints decision deny JSON and exits 0 (rc=$RC out=${OUTJ:0:60})"
OUTJ="$( cd /tmp && cx_payload antigravity "$FL deliver" "$EMPTY" | env -u CLAUDE_PROJECT_DIR bash "$GUARD" 2>"$ERRF" )"; RC=$?
printf '%s' "$OUTJ" | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("decision")=="allow" else 1)' && [ "$RC" -eq 0 ] && grep -q 'NOT CHECKED' "$ERRF" && ok "cx11b-3 a NOT CHECKED Antigravity submit still prints valid JSON" || bad "cx11b-3 a NOT CHECKED Antigravity submit still prints valid JSON (rc=$RC out=${OUTJ:0:60})"
OUTJ="$( cd /tmp && cx_payload antigravity "$FL deliver" "$CLEAN" | env CLAUDE_PROJECT_DIR="$CLEAN" PATH="$CX_NOTOOLS" bash "$GUARD" 2>"$ERRF" )"; RC=$?
[ "$OUTJ" = '{"decision":"allow"}' ] && [ "$RC" -eq 0 ] && ok "cx11b-4 the no-tools tier also answers Antigravity with JSON" || bad "cx11b-4 the no-tools tier also answers Antigravity with JSON (rc=$RC out=${OUTJ:0:60})"
# CX11c every Antigravity deny exits 0 with one JSON object as the only stdout, whatever parser reads the payload.
agy_case() {  # $1 label, $2 want (deny, allow, silent or exit2), $3 payload, then env assignments
  local label="$1" want="$2" body="$3" out rc got; shift 3
  out="$( cd "$EMPTY" && printf '%s' "$body" | env -u CLAUDE_PROJECT_DIR "$@" bash "$GUARD" 2>"$ERRF" )"; rc=$?
  got="$(printf '%s' "$out" | python3 -c 'import json,sys
t=sys.stdin.read()
try: print(json.loads(t).get("decision") if t else "silent")
except ValueError: print("prose")')"
  [ "$rc" -eq 2 ] && [ "$got" = "silent" ] && got="exit2"
  { [ "$want" = "exit2" ] || [ "$rc" -eq 0 ]; } && [ "$got" = "$want" ] && ok "$label" || bad "$label (want=$want got=$got rc=$rc)"
}
CX_NOJQ="$(mktemp -d)"; for b in "$CX_NOTOOLS"/*; do ln -s "$b" "$CX_NOJQ/${b##*/}"; done
ln -s "$(pyenv which python3 2>/dev/null || command -v python3)" "$CX_NOJQ/python3"
BRKP="$(mktemp -d)"; BRK="$BRKP/a [b] c"; cp -R "$D" "$BRK"
SUBJ="\"args\":{\"CommandLine\":\"$FL deliver\"}"
RUNC="\"toolCall\":{\"name\":\"run_command\",$SUBJ}"
for tier in "$PATH" "$CX_NOJQ" "$CX_NOTOOLS"; do
  case "$tier" in "$CX_NOJQ") tn=python3 ;; "$CX_NOTOOLS") tn=no-tools ;; *) tn=jq ;; esac
  agy_case "cx11c-1 no hookEventName is still answered with a deny (tier=$tn)" deny "{$RUNC,\"cwd\":\"$D\"}" PATH="$tier"
  agy_case "cx11c-2 an empty cwd falls back to workspacePaths (tier=$tn)" deny "{$RUNC,\"hookEventName\":\"PreToolUse\",\"cwd\":\"\",\"workspacePaths\":[\"$D\"]}" PATH="$tier"
  agy_case "cx11c-3 a toolCall with no name is scanned (tier=$tn)" deny "{\"toolCall\":{$SUBJ},\"hookEventName\":\"PreToolUse\",\"cwd\":\"$D\"}" PATH="$tier"
  agy_case "cx11c-4 a nested command key does not hide CommandLine (tier=$tn)" deny "{\"toolCall\":{\"name\":\"run_command\",\"args\":{\"CommandLine\":\"$FL deliver\",\"env\":{\"command\":\"ls\"}}},\"hookEventName\":\"PreToolUse\",\"cwd\":\"$D\"}" PATH="$tier"
  agy_case "cx11c-5 another toolCall tool stays silent (tier=$tn)" silent "{\"toolCall\":{\"name\":\"read_file\",$SUBJ},\"hookEventName\":\"PreToolUse\",\"cwd\":\"$D\"}" PATH="$tier"
  agy_case "cx11c-6 a Claude Code payload with a stray toolCall still exits 2 (tier=$tn)" exit2 "{\"hook_event_name\":\"PreToolUse\",\"tool_name\":\"Bash\",\"tool_input\":{\"command\":\"$FL deliver\"},$RUNC,\"hookEventName\":\"PreToolUse\"}" PATH="$tier" CLAUDE_PROJECT_DIR="$D"
  agy_case "cx11c-7 a top-level command with a toolCall that has no command line still exits 2 (tier=$tn)" exit2 "{\"toolCall\":{\"id\":\"1\"},\"command\":\"$FL deliver\"}" PATH="$tier" CLAUDE_PROJECT_DIR="$D"
  agy_case "cx11c-8 an empty tool_input beside a stray toolCall stays silent (tier=$tn)" silent "{\"tool_name\":\"Bash\",\"tool_input\":{},$RUNC}" PATH="$tier" CLAUDE_PROJECT_DIR="$D"
done
agy_case "cx11c-9 BLOCK_UNCHECKED denies on exit 0" deny "{$RUNC,\"cwd\":\"$EMPTY\"}" APP_STORE_GUARD_BLOCK_UNCHECKED=1
agy_case "cx11c-10 required readiness denies on exit 0" deny "{$RUNC,\"cwd\":\"$CLEAN\"}" APP_STORE_GUARD_REQUIRE_READINESS=1
printf '{"enforce":true,"checks":{}}' > "$CLEAN/.app-review-readiness.json"
agy_case "cx11c-11 an enforced readiness file denies on exit 0" deny "{$RUNC,\"cwd\":\"$CLEAN\"}"
# The trap is set just before the guard opens fd 3, so the first find that sees fd 3 holds the scan for the signal.
SLOWB="$(mktemp -d)"; RFIND="$(command -v find)"
printf '#!/bin/bash\nif [ ! -e "%s/started" ] && { : >&3; } 2>/dev/null; then touch "%s/started"; sleep 2; fi\nexec "%s" "$@"\n' "$SLOWB" "$SLOWB" "$RFIND" > "$SLOWB/find"; chmod +x "$SLOWB/find"
for sig in TERM INT; do
  for shape in antigravity claude; do
    rm -f "$SLOWB/started"
    if [ "$shape" = antigravity ]; then printf '{%s,"cwd":"%s"}' "$RUNC" "$D" > "$SLOWB/in"; else cx_payload bash "$FL deliver" "$D" > "$SLOWB/in"; fi
    python3 - "$GUARD" "$SLOWB" "$sig" <<'PY' > "$SLOWB/res"
import json, os, signal, subprocess, sys, time
guard, box, sig = sys.argv[1:4]
env = dict(os.environ, PATH=box + os.pathsep + os.environ["PATH"])
env.pop("CLAUDE_PROJECT_DIR", None)
with open(box + "/in") as src:
    p = subprocess.Popen(["bash", guard], stdin=src, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, text=True,
                         preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
end = time.time() + 60
while not os.path.exists(box + "/started") and time.time() < end:
    time.sleep(0.05)
time.sleep(0.3)
p.send_signal(getattr(signal, "SIG" + sig))
out = p.communicate(timeout=120)[0]
print(p.returncode, json.loads(out)["decision"] if out else "silent")
PY
    want="0 deny"; [ "$shape" = claude ] && want="143 silent"
    [ "$(cat "$SLOWB/res")" = "$want" ] && ok "cx11c-12 $sig during the scan, $shape gets $want" || bad "cx11c-12 $sig during the scan, $shape gets $want (got $(cat "$SLOWB/res"))"
  done
done
# CX11d another tool's payload with a stray toolCall keeps exit 2, whichever of its own keys it carries
CJ="\"$FL deliver\""; NLS='\nls'; ESCF='\u0066'
for tier in "$PATH" "$CX_NOJQ" "$CX_NOTOOLS"; do
  case "$tier" in "$CX_NOJQ") tn=python3 ;; "$CX_NOTOOLS") tn=no-tools ;; *) tn=jq ;; esac
  agy_case "cx11d-1 Copilot with a stray toolCall exits 2 (tier=$tn)" exit2 "{\"toolName\":\"bash\",\"toolArgs\":{\"command\":$CJ},$RUNC}" PATH="$tier" CLAUDE_PROJECT_DIR="$D"
  agy_case "cx11d-2 Grok with a stray toolCall exits 2 (tier=$tn)" exit2 "{$RUNC,\"hookEventName\":\"PreToolUse\",\"toolName\":\"run_terminal_command\",\"toolInput\":{\"command\":$CJ}}" PATH="$tier" CLAUDE_PROJECT_DIR="$D"
  agy_case "cx11d-3 Windsurf with a stray toolCall exits 2 (tier=$tn)" exit2 "{\"agent_action_name\":\"pre_run_command\",\"tool_info\":{\"command_line\":$CJ},$RUNC}" PATH="$tier" CLAUDE_PROJECT_DIR="$D"
  agy_case "cx11d-4 a submit on the first of several lines is denied (tier=$tn)" deny "{\"toolCall\":{\"name\":\"run_command\",\"args\":{\"CommandLine\":\"$FL deliver$NLS\"}},\"cwd\":\"$D\"}" PATH="$tier"
  agy_case "cx11d-5 a submit written with a unicode escape is denied (tier=$tn)" deny "{\"toolCall\":{\"name\":\"run_command\",\"args\":{\"CommandLine\":\"$ESCF${FL#f} deliver\"}},\"cwd\":\"$D\"}" PATH="$tier"
  agy_case "cx11d-6 a cwd that is no folder falls back to workspacePaths (tier=$tn)" deny "{$RUNC,\"cwd\":\"/no/such/folder\",\"workspacePaths\":[\"$D\"]}" PATH="$tier"
  agy_case "cx11d-7 the first real workspacePaths entry is scanned (tier=$tn)" deny "{$RUNC,\"workspacePaths\":[\"/no/such/folder\", \"$BRK\", \"$CLEAN\"]}" PATH="$tier"
  agy_case "cx11d-8 a real cwd wins over workspacePaths (tier=$tn)" allow "{$RUNC,\"workspacePaths\":[\"$D\"],\"cwd\":\"$EMPTY\"}" PATH="$tier"
done
# With no report buffer the live report must stay off stdout. Only sandbox-exec can refuse the buffer, so this runs on macOS.
if [ -n "${SB610:-}" ]; then
  OUTJ="$( cd "$EMPTY" && printf '{%s,"cwd":"%s"}' "$RUNC" "$D" | env -u CLAUDE_PROJECT_DIR sandbox-exec -p "$P610" bash "$GUARD" 2>"$ERRF" )"; RC=$?
  printf '%s' "$OUTJ" | python3 -c 'import json,sys; sys.exit(0 if json.load(sys.stdin)["decision"]=="deny" else 1)' 2>/dev/null && [ "$RC" -eq 0 ] && grep -q 'no temp file available for buffering' "$ERRF" \
    && ok "cx11d-9 an unbuffered Antigravity deny is still the only stdout" || bad "cx11d-9 an unbuffered Antigravity deny is still the only stdout (rc=$RC out=${OUTJ:0:60})"
fi
# CX11e the block message names the findings on the report's finding lines and nothing else
for shape in cursor antigravity; do
  for app in "$D" "$EMPTY"; do
    [ "$app" = "$D" ] && what="a blocked app" || what="an unchecked app"
    OUTJ="$( cd "$EMPTY" && cx_payload "$shape" "$FL deliver" "$app" | env -u CLAUDE_PROJECT_DIR APP_STORE_GUARD_BLOCK_UNCHECKED=1 bash "$GUARD" 2>"$ERRF" )"
    printf '%s' "$OUTJ" | python3 -c '
import json, pathlib, re, sys
d = json.load(sys.stdin)
said = (d.get("reason") or d.get("agent_message")).split("Critical findings. ")[1].split("Fix each")[0].split()
want = sorted(set(re.findall(r"(?m)^  \[CRITICAL\] (\S+)  ", pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))))
sys.exit(0 if sorted(said) == (want or ["listed.", "none"]) else 1)' "$ERRF" 2>/dev/null \
      && ok "cx11e $shape names only real finding IDs for $what" || bad "cx11e $shape names only real finding IDs for $what (out=${OUTJ:0:500})"
  done
done
# CX11f a signal to the whole process group still gives one JSON object. A child that was just forked can run the trap before
# bash resets it. That race is rare, so the shadowed find below signals the group and then runs the guard's own trap in a child.
cat > "$SLOWB/env" <<'ENVF'
trap() { case "$1" in *emit_report*) GUARD_TRAP="$1" ;; esac; builtin trap "$@"; }
find() {
  if [ "$BASH_SUBSHELL" -gt 0 ] && [ -n "${GUARD_TRAP:-}" ] && [ ! -e "$SLOWB/child" ] && { : >&3; } 2>/dev/null; then
    touch "$SLOWB/child"; builtin trap '' TERM; kill -TERM "-$$"; eval "$GUARD_TRAP"
  fi
  command find "$@"
}
ENVF
for shape in cursor antigravity; do
  rm -f "$SLOWB/child"; cx_payload "$shape" "$FL deliver" "$D" > "$SLOWB/in"
  SLOWB="$SLOWB" python3 - "$GUARD" "$SLOWB" <<'PY' > "$SLOWB/res" 2>&1
import json, os, subprocess, sys
guard, box = sys.argv[1:3]
env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
env["BASH_ENV"] = box + "/env"
with open(box + "/in") as src:
    r = subprocess.run(["bash", guard], stdin=src, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, text=True, start_new_session=True, timeout=120)
try:
    d = json.loads(r.stdout)
    said = d.get("decision") or d.get("permission")
except ValueError:
    said = "%d replies" % r.stdout.count("{")
print(r.returncode, said, "child" if os.path.exists(box + "/child") else "no child")
PY
  want="0 deny child"; [ "$shape" = cursor ] && want="143 deny child"
  [ "$(cat "$SLOWB/res")" = "$want" ] && ok "cx11f a process-group signal gives $shape one JSON object" || bad "cx11f a process-group signal gives $shape one JSON object (want=$want got=$(cat "$SLOWB/res"))"
done
rm -rf "$SLOWB" "$CX_NOJQ" "$BRKP"
rm -rf "$CLEAN" "$D" "$EMPTY" "$ERRF"

# CX16 a managed Expo config with single-quoted keys is read like a double-quoted one
D="$(mktemp -d)"; printf '{"dependencies":{"expo":"51.0.0"}}' > "$D/package.json"
printf "export default {\n  expo: { android: { 'permissions': ['android.permission.READ_SMS'] } }\n};\n" > "$D/app.config.js"
rr_hook "eas submit -p android" "$D"
[ "$RC" -eq 2 ] && rr_has 'GOOGLE-PERM-SMS-CALLLOG' && ok "cx16-1 a single-quoted permissions key is read" || bad "cx16-1 a single-quoted permissions key is read (rc=$RC)"
printf "export default { expo: { android: { 'isAndroidBackgroundLocationEnabled': true } } };\n" > "$D/app.config.js"
rr_hook "eas submit -p android" "$D"
[ "$RC" -eq 2 ] && rr_has 'GOOGLE-PERM-BACKGROUND-LOCATION' && ok "cx16-2 a single-quoted background location flag is read" || bad "cx16-2 a single-quoted background location flag is read (rc=$RC)"
printf '{"dependencies":{"expo":"51.0.0","expo-camera":"15.0.0"}}' > "$D/package.json"
printf "export default { expo: { ios: { infoPlist: { 'NSCameraUsageDescription': 'Scan receipts' } } } };\n" > "$D/app.config.js"
rr_hook "eas submit -p ios" "$D"
! rr_has 'Camera module in the Expo app' && ok "cx16-3 a single-quoted camera purpose key is read" || bad "cx16-3 a single-quoted camera purpose key is read (rc=$RC)"
rm -rf "$D"

# CX17 with no jq and no python3, a Copilot toolArgs JSON string is still parsed (that tier reads no payload cwd)
D="$(mk_ios_bad)"
P_CS="$(cx_payload copilot-str "$FL deliver" "$D")"
OUT="$( cd /tmp && printf '%s' "$P_CS" | env CLAUDE_PROJECT_DIR="$D" PATH="$CX_NOTOOLS" bash "$GUARD" 2>&1 )"; RC=$?
[ "$RC" -eq 2 ] && grep -q 'App Store Compliance Guard' <<<"$OUT" && ok "cx17-1 a Copilot toolArgs string is parsed on the no-tools tier" || bad "cx17-1 a Copilot toolArgs string is parsed on the no-tools tier (rc=$RC bytes=${#OUT})"
P_CS="$(cx_payload copilot-str "ls -la" "$D")"
OUT="$( cd /tmp && printf '%s' "$P_CS" | env CLAUDE_PROJECT_DIR="$D" PATH="$CX_NOTOOLS" bash "$GUARD" 2>&1 )"; RC=$?
[ "$RC" -eq 0 ] && [ -z "$OUT" ] && ok "cx17-2 an ordinary Copilot command stays silent on the no-tools tier" || bad "cx17-2 an ordinary Copilot command stays silent on the no-tools tier (rc=$RC)"
rm -rf "$D"

# CX18 only real shell tool names carry a command. a read-only MCP tool named like a terminal is silent
D="$(mk_ios_bad)"
for tn in jq python3; do
  TP="$PATH"; [ "$tn" = python3 ] && { TP="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head tail mktemp cat rm printf wc sort uniq cut plutil xmllint dirname basename date env ls python3; do p="$([ "$b" = python3 ] && pyenv which python3 2>/dev/null || command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$TP/$b"; done; }
  for t in mcp__terminal__explain_command mcp__shell__lint myTerminalHelper; do
    OUT="$( cd /tmp && cx_payload bash "$FL deliver" "$D" "$t" | env -u CLAUDE_PROJECT_DIR PATH="$TP" bash "$GUARD" 2>&1 )"; RC=$?
    [ "$RC" -eq 0 ] && [ -z "$OUT" ] && ok "cx18 $t stays silent (tier=$tn)" || bad "cx18 $t stays silent (tier=$tn rc=$RC)"
  done
  for t in run_in_terminal runInTerminal PowerShell execute_cmd; do
    RC="$( cd /tmp && cx_payload bash "$FL deliver" "$D" "$t" | env -u CLAUDE_PROJECT_DIR PATH="$TP" bash "$GUARD" >/dev/null 2>&1; echo $? )"
    [ "$RC" = "2" ] && ok "cx18 $t is scanned (tier=$tn)" || bad "cx18 $t is scanned (tier=$tn rc=$RC)"
  done
  [ "$tn" = python3 ] && rm -rf "$TP"
done
rm -rf "$D" "$CX_NOTOOLS"

# 656 a bare native project under a root framework app is its own app, unless a root build file pulls it in
mk_fw_root_plus_native() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/App" "$d/native/Legacy/Legacy.xcodeproj" "$d/native/Legacy/Legacy"
  printf '{"expo":{"name":"root"}}' > "$d/app.json"
  printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$d/ios/App/Info.plist"
  printf '%s' "$PLIST_EMPTY" > "$d/ios/App/PrivacyInfo.xcprivacy"
  printf 'let policy="https://root.example.io/privacy-policy"\n' > "$d/ios/App/R.swift"
  printf 'X=1;\n' > "$d/native/Legacy/Legacy.xcodeproj/project.pbxproj"
  printf '<plist><dict></dict></plist>' > "$d/native/Legacy/Legacy/Info.plist"
  printf 'import CoreLocation\nlet m=CLLocationManager()\n' > "$d/native/Legacy/Legacy/L.swift"
  echo "$d"
}
D="$(mk_fw_root_plus_native)"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$(grep -c '^App\. ' <<<"$OUT")" -eq 2 ] && grep -q "^App\. $D/native/Legacy$" <<<"$OUT" && [ "$RC" -eq 2 ] && ok "i656-1 a bare Xcode project under a root Expo app is scanned on its own" || bad "i656-1 a bare Xcode project under a root Expo app is scanned on its own (rc=$RC sections=$(grep -c '^App\. ' <<<"$OUT"))"
mkdir -p "$D/ios/App.xcworkspace"; printf '<Workspace><FileRef location="group:../native/Legacy/Legacy.xcodeproj"></FileRef></Workspace>\n' > "$D/ios/App.xcworkspace/contents.xcworkspacedata"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
! grep -q '^App\. ' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "i656-2 a nested project the root workspace references stays merged" || bad "i656-2 a nested project the root workspace references stays merged (rc=$RC)"
rm -rf "$D"
D="$(mk_fw_root_plus_native)"; rm -rf "$D/native"
mkdir -p "$D/android/app" "$D/libs/legacy/src/main"
printf "include ':app', ':legacy'\nproject(':legacy').projectDir = new File('../libs/legacy')\n" > "$D/android/settings.gradle"
printf 'apply plugin: "com.android.application"\n' > "$D/android/app/build.gradle"
printf 'apply plugin: "com.android.application"\nandroid { defaultConfig { targetSdkVersion 36 } }\n' > "$D/libs/legacy/build.gradle"
printf '<manifest/>' > "$D/libs/legacy/src/main/AndroidManifest.xml"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
! grep -q '^App\. ' <<<"$OUT" && ok "i656-3 an Android project the root settings.gradle includes stays merged" || bad "i656-3 an Android project the root settings.gradle includes stays merged (rc=$RC sections=$(grep -c '^App\. ' <<<"$OUT"))"
rm -f "$D/android/settings.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^App\. $D/libs/legacy$" <<<"$OUT" && ok "i656-4 the same Android project with no shared build file is its own app" || bad "i656-4 the same Android project with no shared build file is its own app (rc=$RC)"
rm -rf "$D"
# 2446 an app project found before a library project still splits off. Under pipefail the loop status came from the last file.
D="$(mk_fw_root_plus_native)"; rm -rf "$D/native/Legacy/Legacy.xcodeproj"
for i in 01 02 03 04 05 06 07 08 09 10 11 12; do
  mkdir -p "$D/native/Legacy/Libs/L$i/L$i.xcodeproj"
  printf 'productType = "com.apple.product-type.framework";\n' > "$D/native/Legacy/Libs/L$i/L$i.xcodeproj/project.pbxproj"
done
mkdir -p "$D/native/Legacy/Legacy.xcodeproj"; printf 'productType = "com.apple.product-type.application";\n' > "$D/native/Legacy/Legacy.xcodeproj/project.pbxproj"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^App\. $D/native/Legacy$" <<<"$OUT" && ! grep -q "^App\. $D/native/Legacy/Libs" <<<"$OUT" && ok "2446-1 an Xcode app beside twelve library projects is still its own app" || bad "2446-1 an Xcode app beside twelve library projects is still its own app (rc=$RC)"
rm -rf "$D"
D="$(mk_fw_root_plus_native)"; rm -rf "$D/native"
mkdir -p "$D/android/app" "$D/libs/legacy/src/main"
printf 'apply plugin: "com.android.application"\n' > "$D/android/app/build.gradle"
printf '<manifest/>' > "$D/libs/legacy/src/main/AndroidManifest.xml"
for i in 01 02 03 04 05 06 07 08 09 10 11 12; do
  mkdir -p "$D/libs/legacy/m$i"; printf 'apply plugin: "com.android.library"\n' > "$D/libs/legacy/m$i/build.gradle"
done
printf 'apply plugin: "com.android.application"\nandroid { defaultConfig { targetSdkVersion 36 } }\n' > "$D/libs/legacy/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^App\. $D/libs/legacy$" <<<"$OUT" && ok "2446-2 an Android app beside twelve library modules is still its own app" || bad "2446-2 an Android app beside twelve library modules is still its own app (rc=$RC)"
# Control. the same tree with only library modules stays in the root scan.
printf 'apply plugin: "com.android.library"\n' > "$D/libs/legacy/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
! grep -q '^App\. ' <<<"$OUT" && ok "2446-3 a nested tree of library modules only stays in the root scan" || bad "2446-3 a nested tree of library modules only stays in the root scan (rc=$RC)"
# A native host that names only DefaultReactNativeHost embeds the root app, so it stays in the root scan.
printf 'apply plugin: "com.android.application"\n' > "$D/libs/legacy/build.gradle"
mkdir -p "$D/libs/legacy/src/main/java"; printf 'class MainApplication { val host = object : DefaultReactNativeHost(this) {} }\n' > "$D/libs/legacy/src/main/java/MainApplication.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
! grep -q '^App\. ' <<<"$OUT" && ok "2446-4 a host naming only DefaultReactNativeHost stays in the root scan" || bad "2446-4 a host naming only DefaultReactNativeHost stays in the root scan (rc=$RC)"
rm -rf "$D"
# Scanning a folder named src through a cache-named path keeps the root. Only the src variant of the prune reads it.
D="$(mktemp -d)"; mkdir -p "$D/real/src"
printf '<html></html>' > "$D/real/src/index.html"; printf 'document.cookie = "a=1";\n' > "$D/real/src/app.js"
ln -s "$D/real/src" "$D/.next"
OUT="$(bash "$GUARD" "$D/.next//" 2>&1)"
grep -q 'WEB-COOKIE-CONSENT' <<<"$OUT" && ok "2446-5 a folder named src reached as .next// is scanned, not pruned" || bad "2446-5 a folder named src reached as .next// is scanned, not pruned"
rm -rf "$D"
# Glob characters in the scanned path are escaped, so a root named like a cache is still walked whole.
D="$(mktemp -d)"; P="$D/a[x]b?c/.next"; mkdir -p "$P/app/src/main"; printf '<manifest/>' > "$P/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 36 }\n buildTypes { release { minifyEnabled true } } }\n' > "$P/app/build.gradle"
OUT="$(bash "$GUARD" "$P" 2>&1)"
grep -q 'Android=1' <<<"$OUT" && ! grep -q 'ANDROID-R8-OPTIMIZATION-MISSING' <<<"$OUT" && ok "2446-6 a root named .next under a path with [ ] and ? keeps its gradle files" || bad "2446-6 a root named .next under a path with [ ] and ? keeps its gradle files"
rm -rf "$D"
# nolock_has gives the same answer with and without its grep_has shortcut, in all three cases.
D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf 'export const x = 1;\n' > "$D/app.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-TRACKING-TECHNOLOGIES' <<<"$OUT" && bad "2446-7 no tracker anywhere stays silent" || ok "2446-7 no tracker anywhere stays silent"
printf '{"packages":{"node_modules/x":{"resolved":"https://r.example/hotjar.tgz"}}}\n' > "$D/package-lock.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-TRACKING-TECHNOLOGIES' <<<"$OUT" && bad "2446-8 a tracker named only in a lockfile stays silent" || ok "2446-8 a tracker named only in a lockfile stays silent"
printf 'hotjar.init(1);\n' > "$D/app.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-TRACKING-TECHNOLOGIES' <<<"$OUT" && ok "2446-9 the same tracker in app code fires" || bad "2446-9 the same tracker in app code fires"
rm -rf "$D"

# R3 round 3 review. every input below is one where main scanned or reported, and the branch must too
FL="fast""lane"
# R3-1 a git message that sits inside a command substitution is never blanked
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
rr_hook "git commit -m safe \$(bash -c 'eval \"\$1\"' -m '$FL deliver')" "$D"
[ "$RC" -eq 2 ] && rr_has 'Camera used without' && ok "r3-1 a submit inside a command substitution in a git commit is scanned" || bad "r3-1 a submit inside a command substitution in a git commit is scanned (rc=$RC)"
BT='`'
rr_hook "git commit -m safe ${BT}bash -c 'eval \"\$1\"' -m '$FL deliver'${BT}" "$D"
[ "$RC" -eq 2 ] && ok "r3-1b a submit inside a backtick substitution in a git commit is scanned" || bad "r3-1b a submit inside a backtick substitution in a git commit is scanned (rc=$RC)"
# R3-2 a wrapped Apple upload (npm run, make) keeps the Apple checks next to an Android build
printf '{"scripts":{"submit-ios":"%s deliver","ship":"%s deliver"}}\n' "$FL" "$FL" > "$D/package.json"
printf 'ship:\n\t%s deliver\n' "$FL" > "$D/Makefile"
GW="./gradle""w bundle""Release"
for c in "$GW && npm run submit-ios" "$GW && npm run ship" "$GW && make ship" "$GW && make ship-ios"; do
  rr_hook "$c" "$D"
  [ "$RC" -eq 2 ] && rr_has 'Camera used without' && ! rr_has 'Command targets Android only' && ok "r3-2 Apple checks stay on. $c" || bad "r3-2 Apple checks stay on. $c (rc=$RC)"
done
rr_hook "$GW" "$D"
rr_has 'Command targets Android only' && ok "r3-2b a plain Android build next to a package.json stays Android only" || bad "r3-2b a plain Android build next to a package.json stays Android only (rc=$RC)"
rm -rf "$D"
# R3-3 the comment stripper never drops compiled code after an escaped raw delimiter, a regex literal, or a Rust raw string
for src in 'let text = #"""
\#"""#
/*
"""#' 'let pattern = #/[/*]/#' 'let pattern = /[/*]/' 'let s = "a" + #"\#"/*"#'; do
  D="$(mk_rr_ios '' "import AVFoundation
$src
let camera = AVCaptureDevice.default(for: .video)")"
  rr_run "$D"
  rr_has 'Camera used without NSCameraUsageDescription' && [ "$RC" -eq 2 ] && ok "r3-3 the camera call survives. ${src%%$'\n'*}" || bad "r3-3 the camera call survives. ${src%%$'\n'*} (rc=$RC)"
  rm -rf "$D"
done
for rs in 'let s = r#"
/*
"#;' 'let p = r"C:\"; let q = "/*";' 'let b = br#"x"#; let q = r"\"; let t = "/*";'; do
  D="$(mk_rr_ios '' 'import AVFoundation')"
  printf '%s\nlet camera = "AVCaptureDevice";\n' "$rs" > "$D/App/lib.rs"
  rr_run "$D"
  rr_has 'Camera used without NSCameraUsageDescription' && [ "$RC" -eq 2 ] && ok "r3-3 a Rust raw string keeps the code after it. ${rs%%$'\n'*}" || bad "r3-3 a Rust raw string keeps the code after it. ${rs%%$'\n'*} (rc=$RC)"
  rm -rf "$D"
done
D="$(mk_rr_ios '' 'import AVFoundation
/* a real
 * multiline AVCaptureDevice comment */')"
rr_run "$D"
rr_has 'Camera used without' && ok "r3-3b a mention inside a block comment counts as a trigger, as in 1.0.0" || bad "r3-3b a mention inside a block comment counts as a trigger, as in 1.0.0 (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'import AVFoundation
/* an unmarked line inside a block counts as code, as in 1.0.0
   AVCaptureDevice.default(for: .video) */')"
rr_run "$D"
rr_has 'Camera used without' && ok "r3-3c an unmarked line inside a block counts, as in 1.0.0" || bad "r3-3c an unmarked line inside a block counts, as in 1.0.0 (rc=$RC)"
rm -rf "$D"
# R3-4 translation text never proves StoreKit or a restore control
D="$(mk_rr_ios '' 'import Stripe')"
mkdir -p "$D/App/en.lproj"; printf '"help" = "StoreKit";\n"restore" = "Restore Purchases";\n' > "$D/App/en.lproj/InfoPlist.strings"
rr_run "$D"
rr_has 'APPLE-3.1.1-EXTERNAL-PAYMENT' && [ "$RC" -eq 2 ] && ok "r3-4 StoreKit named only in InfoPlist.strings does not hide an external payment SDK" || bad "r3-4 StoreKit named only in InfoPlist.strings does not hide an external payment SDK (rc=$RC)"
rm -rf "$D"
# R3-8 the no-parser fallback stays quiet for a read tool, like jq and python3 do
D="$(mk_ios_bad)"
NOP="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil xmllint dirname basename date; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$NOP/$b"; done
OUT="$(printf '{"tool_name":"Read","tool_input":{"command":"%s deliver"}}' "$FL" | PATH="$NOP" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && [ -z "$OUT" ] && ok "r3-8 a Read payload stays quiet without jq or python3" || bad "r3-8 a Read payload stays quiet without jq or python3 (rc=$RC bytes=${#OUT})"
OUT="$(printf '{"tool_name":"Bash","tool_input":{"command":"%s deliver"}}' "$FL" | PATH="$NOP" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && ok "r3-8b a Bash payload is still scanned without jq or python3" || bad "r3-8b a Bash payload is still scanned without jq or python3 (rc=$RC)"
OUT="$(printf '{"toolName":"run_terminal_command","toolInput":{"command":"%s deliver"}}' "$FL" | PATH="$NOP" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && ok "r3-8c a Grok payload is still scanned without jq or python3" || bad "r3-8c a Grok payload is still scanned without jq or python3 (rc=$RC)"
OUT="$(printf '{"tool_info":{"command_line":"%s deliver"}}' "$FL" | PATH="$NOP" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && ok "r3-8d a Windsurf payload with no tool name is still scanned without jq or python3" || bad "r3-8d a Windsurf payload with no tool name is still scanned without jq or python3 (rc=$RC)"
rm -rf "$D" "$NOP"
# R3-M a clean nested native project never takes the scan away from a managed Expo root with no native folder
D="$(mktemp -d)"; mkdir -p "$D/src" "$D/native/Legacy/Legacy.xcodeproj" "$D/native/Legacy/Legacy"
printf '{"expo":{"name":"root"}}' > "$D/app.json"
printf 'export function signIn(){}\nexport function createAccount(){}\n' > "$D/src/auth.ts"
printf 'X=1;\n' > "$D/native/Legacy/Legacy.xcodeproj/project.pbxproj"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/native/Legacy/Legacy/Info.plist"
printf '%s' "$PLIST_EMPTY" > "$D/native/Legacy/Legacy/PrivacyInfo.xcprivacy"
printf 'let x = 1\n' > "$D/native/Legacy/Legacy/L.swift"
rr_run "$D"
rr_has 'APPLE-5.1.1-NO-ACCOUNT-DELETION' && [ "$RC" -eq 2 ] && ok "r3-M a managed Expo root keeps its account deletion finding beside a clean native child" || bad "r3-M a managed Expo root keeps its account deletion finding beside a clean native child (rc=$RC)"
rm -rf "$D"

# R4 round 4 review. each input is one where main scanned or reported, or a real submit went unchecked
FL="fast""lane"
GW="./gradle""w bundle""Release"
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
# R4-1 a git alias or any git global option other than -C keeps the whole command scanned
rr_hook "git -c 'alias.ship=!f() { eval \"\$3\"; }; f' ship commit -m '$FL deliver'" "$D"
[ "$RC" -eq 2 ] && ok "r4-1 a git alias that runs its argument is scanned" || bad "r4-1 a git alias that runs its argument is scanned (rc=$RC)"
rr_hook "git -C . commit -m 'release notes for $FL deliver'" "$D"
[ "$RC" -eq 0 ] && ok "r4-1b a plain git -C commit message stays text" || bad "r4-1b a plain git -C commit message stays text (rc=$RC)"
# R4-2 only a known harmless command may sit beside an Android build and keep it Android only
mkdir -p "$D/scripts"; printf 'import os\nos.system("%s deliver")\n' "$FL" > "$D/scripts/upload.py"
printf '%s deliver\n' "$FL" > "$D/scripts/upload.sh"
for c in "$GW && python3 scripts/upload.py" "$GW && node scripts/upload.js" "$GW && ruby scripts/upload.rb" "$GW && scripts/upload.sh" "$GW && ./upload" "$GW && deno run up.ts"; do
  rr_hook "$c" "$D"
  [ "$RC" -eq 2 ] && ! rr_has 'Command targets Android only' && ok "r4-2 Apple checks stay on. $c" || bad "r4-2 Apple checks stay on. $c (rc=$RC)"
done
for c in "$GW && echo done" "cd android && $GW" "export X=1; $GW" "$GW; ls"; do
  rr_hook "$c" "$D"
  rr_has 'Command targets Android only' && ok "r4-2b stays Android only. $c" || bad "r4-2b stays Android only. $c (rc=$RC)"
done
rm -rf "$D"
# R4-3 an empty or project-less ios folder never counts as the root's own platform
D="$(mktemp -d)"; mkdir -p "$D/src" "$D/ios" "$D/native/Legacy/Legacy.xcodeproj" "$D/native/Legacy/Legacy"
printf '{"expo":{"name":"root"}}' > "$D/app.json"
printf 'export function signIn(){}\nexport function createAccount(){}\n' > "$D/src/auth.ts"
printf 'X=1;\n' > "$D/native/Legacy/Legacy.xcodeproj/project.pbxproj"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/native/Legacy/Legacy/Info.plist"
printf '%s' "$PLIST_EMPTY" > "$D/native/Legacy/Legacy/PrivacyInfo.xcprivacy"
printf 'let x = 1\n' > "$D/native/Legacy/Legacy/L.swift"
rr_run "$D"
rr_has 'APPLE-5.1.1-NO-ACCOUNT-DELETION' && [ "$RC" -eq 2 ] && ok "r4-3 an empty ios folder does not split the native child off a managed Expo root" || bad "r4-3 an empty ios folder does not split the native child off a managed Expo root (rc=$RC)"
rm -rf "$D"
# R4-4 a // inside a JavaScript or Swift regex literal is not a comment
for src in 'const pattern = /[//]/; const camera = "AVCaptureDevice";' 'const u = x.replace(/https?:\/\//, ""); const camera = "AVCaptureDevice";'; do
  D="$(mk_rr_ios '' 'import AVFoundation')"
  printf '%s\n' "$src" > "$D/App/bridge.js"
  rr_run "$D"
  rr_has 'Camera used without NSCameraUsageDescription' && [ "$RC" -eq 2 ] && ok "r4-4 the code after a regex survives. $src" || bad "r4-4 the code after a regex survives. $src (rc=$RC)"
  rm -rf "$D"
done
D="$(mk_rr_ios '' 'import AVFoundation
  // AVCaptureDevice on its own line
let x = 1')"
rr_run "$D"
rr_has 'Camera used without' && ok "r4-4b a whole-line comment counts as a trigger, as in 1.0.0" || bad "r4-4b a whole-line comment counts as a trigger, as in 1.0.0 (rc=$RC)"
rm -rf "$D"
# R4-7 the no-parser fallback trusts a tool name only when the payload names exactly one
D="$(mk_ios_bad)"
NOP="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil xmllint dirname basename date; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$NOP/$b"; done
OUT="$(printf '{"metadata":{"tool_name":"Read"},"tool_name":"Bash","tool_input":{"command":"%s deliver"}}' "$FL" | PATH="$NOP" CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && ok "r4-7 a nested tool_name never hides a Bash submit without jq or python3" || bad "r4-7 a nested tool_name never hides a Bash submit without jq or python3 (rc=$RC)"
rm -rf "$D" "$NOP"
# R4-9 workspace runners resolve the selected package's script
D="$(mktemp -d)"; mkdir -p "$D/apps/x/App"
printf '{"name":"root","private":true,"workspaces":["apps/*"]}\n' > "$D/package.json"
printf '{"name":"x","scripts":{"ship-it":"%s deliver"}}\n' "$FL" > "$D/apps/x/package.json"
printf '{"name":"x","targets":{"ship-it":{"executor":"nx:run-commands","options":{"command":"%s deliver"}}}}\n' "$FL" > "$D/apps/x/project.json"
printf '<plist><dict></dict></plist>' > "$D/apps/x/App/Info.plist"; mkdir -p "$D/apps/x/App.xcodeproj"; printf 'X=1;\n' > "$D/apps/x/App.xcodeproj/project.pbxproj"
printf 'import AVFoundation\nlet d = AVCaptureDevice.default(for: .video)\n' > "$D/apps/x/App/A.swift"
for c in "yarn workspace x ship-it" "pnpm --filter x ship-it" "pnpm --filter x run ship-it" "npm -w x run ship-it" "npm --prefix apps/x run ship-it" "turbo run ship-it" "npx turbo run ship-it --filter=x" "nx run x:ship-it" "npx nx run x:ship-it" "lerna run ship-it" "bun --filter x run ship-it"; do
  rr_hook "$c" "$D"
  [ "$RC" -eq 2 ] && ok "r4-9 a workspace runner is scanned. $c" || bad "r4-9 a workspace runner is scanned. $c (rc=$RC)"
done
rr_hook "yarn workspace x lint" "$D"
[ "$RC" -eq 0 ] && [ -z "$OUT" ] && ok "r4-9b a workspace runner with a harmless script stays quiet" || bad "r4-9b a workspace runner with a harmless script stays quiet (rc=$RC)"
mkdir -p "$D/apps/web"; printf '{"name":"web","scripts":{"build":"next build"}}\n' > "$D/apps/web/package.json"
printf '{"name":"x","scripts":{"ship-it":"%s deliver","build":"eas build -p ios"}}\n' "$FL" > "$D/apps/x/package.json"
for c in "pnpm --filter web build" "yarn workspace web build" "npm --prefix apps/web run build" "npm -w web run build"; do
  rr_hook "$c" "$D"
  [ "$RC" -eq 0 ] && ok "r4-9c a named web package never inherits the mobile package script. $c" || bad "r4-9c a named web package never inherits the mobile package script. $c (rc=$RC)"
done
rr_hook "pnpm --filter x build" "$D"
[ "$RC" -eq 2 ] && ok "r4-9d the named mobile package build script is scanned" || bad "r4-9d the named mobile package build script is scanned (rc=$RC)"
rm -rf "$D"

# R4P the persona review on real monorepo layouts
# R4P-1 a local Expo native module (an Android library) never becomes its own app
D="$(mktemp -d)"; mkdir -p "$D/android/app/src/main" "$D/modules/pay/android/src/main/java"
printf '{"expo":{"name":"root"}}' > "$D/app.json"
printf '{"dependencies":{"expo":"52","react-native":"0.76"}}' > "$D/package.json"
printf 'apply plugin: "com.android.application"\nandroid { defaultConfig { targetSdkVersion 36 } }\n' > "$D/android/app/build.gradle"
printf '<manifest/>' > "$D/android/app/src/main/AndroidManifest.xml"
printf 'apply plugin: "com.android.library"\n' > "$D/modules/pay/android/build.gradle"
printf '<manifest/>' > "$D/modules/pay/android/src/main/AndroidManifest.xml"
printf 'import com.stripe.android.Stripe\n' > "$D/modules/pay/android/src/main/java/Pay.kt"
rr_run "$D"
! rr_has '^App\. ' && ok "r4p-1 a local native library module stays with the app that uses it" || bad "r4p-1 a local native library module stays with the app that uses it (rc=$RC)"
rm -rf "$D"
# R4P-2 a Tuist Project.swift purpose string counts as the key
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
printf 'let project = Project(name: "App", targets: [.target(name: "App", infoPlist: .extendingDefault(with: ["NSCameraUsageDescription": "Scan receipts to log expenses"]))])\n' > "$D/Project.swift"
rr_run "$D"
! rr_has 'Camera used without' && ok "r4p-2 a camera key set in Tuist Project.swift counts" || bad "r4p-2 a camera key set in Tuist Project.swift counts (rc=$RC)"
rm -rf "$D"
# R4P-3 only a folder named exactly like demo or sample is a demo. resample and sample-store are real apps
for name in resample sample-store; do
  D="$(mktemp -d)"; mkdir -p "$D/ios/Main" "$D/apps/$name/Store.xcodeproj" "$D/apps/$name/Store"
  printf '{"expo":{"name":"root"}}' > "$D/app.json"
  printf '<plist><dict><key>NSLocationWhenInUseUsageDescription</key><string>Show nearby stores</string></dict></plist>' > "$D/ios/Main/Info.plist"
  mkdir -p "$D/ios/Main.xcodeproj"; printf 'X=1;\n' > "$D/ios/Main.xcodeproj/project.pbxproj"
  printf 'X=1;\n' > "$D/apps/$name/Store.xcodeproj/project.pbxproj"
  printf '<plist><dict></dict></plist>' > "$D/apps/$name/Store/Info.plist"
  printf 'import CoreLocation\nlet m = CLLocationManager()\n' > "$D/apps/$name/Store/S.swift"
  rr_run "$D"
  rr_has "^App\. $D/apps/$name$" && ok "r4p-3 apps/$name is scanned as its own app" || bad "r4p-3 apps/$name is scanned as its own app (rc=$RC)"
  rm -rf "$D"
done
# R4P-4 a native StoreKit app needs a real restore call. a plugin's purchase list does not count
D="$(mk_rr_ios '' 'import StoreKit
let p: SKProduct? = nil
func load() { getAvailablePurchases() }')"
rr_run "$D"
rr_has 'APPLE-RESTORE-PURCHASES-MISSING' && ok "r4p-4 a StoreKit app with only getAvailablePurchases still needs Restore Purchases" || bad "r4p-4 a StoreKit app with only getAvailablePurchases still needs Restore Purchases (rc=$RC)"
rm -rf "$D"

# R5 round 5 review
FL="fast""lane"
GW="./gradle""w bundle""Release"
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
# R5-1 a harmless-looking command beside an Android build is trusted only without any substitution, and git is never trusted
for c in "$GW && echo \"\$(python3 scripts/upload.py)\"" "$GW && echo \`./up.sh\`" "$GW && git upload" "$GW && cat <(./up.sh)"; do
  rr_hook "$c" "$D"
  [ "$RC" -eq 2 ] && ! rr_has 'Command targets Android only' && ok "r5-1 Apple checks stay on. $c" || bad "r5-1 Apple checks stay on. $c (rc=$RC)"
done
rm -rf "$D"
# R5-2 a // or /* inside a regex never hides code, even with a space before it
for src in 'const pattern = /[ //]/; const camera = "AVCaptureDevice";' 'const pattern = /[ /*]/; const camera = "AVCaptureDevice"; /* tail */' 'const s = "a\
/* not a comment";
const camera = "AVCaptureDevice";'; do
  D="$(mk_rr_ios '' 'import AVFoundation')"
  printf '%s\n' "$src" > "$D/App/bridge.js"
  rr_run "$D"
  rr_has 'Camera used without NSCameraUsageDescription' && [ "$RC" -eq 2 ] && ok "r5-2 the code survives. ${src%%$'\n'*}" || bad "r5-2 the code survives. ${src%%$'\n'*} (rc=$RC)"
  rm -rf "$D"
done
# R5-3 an option in a later command never scopes the runner. the root package script still counts
D="$(mktemp -d)"; mkdir -p "$D/apps/web" "$D/App"
printf '{"name":"root","scripts":{"ship":"%s deliver"}}\n' "$FL" > "$D/package.json"
printf '{"name":"web","scripts":{"ship":"echo web"}}\n' > "$D/apps/web/package.json"
printf '<plist><dict></dict></plist>' > "$D/App/Info.plist"; mkdir -p "$D/App.xcodeproj"; printf 'X=1;\n' > "$D/App.xcodeproj/project.pbxproj"
printf 'import AVFoundation\nlet d = AVCaptureDevice.default(for: .video)\n' > "$D/App/A.swift"
rr_hook "npm run ship && echo --prefix apps/web" "$D"
[ "$RC" -eq 2 ] && ok "r5-3 a later echo --prefix never hides the root script" || bad "r5-3 a later echo --prefix never hides the root script (rc=$RC)"
# R5-5 recursive runners read every package, and a scoped name matches in full
printf '{"name":"root"}\n' > "$D/package.json"; mkdir -p "$D/apps/mob"
printf '{"name":"@mobile/web","scripts":{"ship":"%s deliver"}}\n' "$FL" > "$D/apps/mob/package.json"
for c in "npm --workspaces run ship" "npm run ship --workspaces" "pnpm -r run ship" "pnpm --recursive run ship" "yarn workspaces foreach run ship" "pnpm --filter @mobile/web ship"; do
  rr_hook "$c" "$D"
  [ "$RC" -eq 2 ] && ok "r5-5 scanned. $c" || bad "r5-5 scanned. $c (rc=$RC)"
done
rr_hook "pnpm --filter @other/web ship" "$D"
[ "$RC" -eq 2 ] && ok "r5-5b an unknown scoped package falls back to every package" || bad "r5-5b an unknown scoped package falls back to every package (rc=$RC)"
rm -rf "$D"
# R5-7 an Xcode framework project never splits off as its own app
D="$(mktemp -d)"; mkdir -p "$D/ios/Main.xcodeproj" "$D/ios/Main" "$D/modules/Pay/Pay.xcodeproj" "$D/modules/Pay/Pay"
printf '{"expo":{"name":"root"}}' > "$D/app.json"
printf 'X=1;\n' > "$D/ios/Main.xcodeproj/project.pbxproj"
printf '<plist><dict><key>NSCameraUsageDescription</key><string>Scan receipts</string></dict></plist>' > "$D/ios/Main/Info.plist"
printf 'productType = "com.apple.product-type.framework";\n' > "$D/modules/Pay/Pay.xcodeproj/project.pbxproj"
printf '<plist><dict></dict></plist>' > "$D/modules/Pay/Pay/Info.plist"
printf 'import AVFoundation\nlet d = AVCaptureDevice.default(for: .video)\n' > "$D/modules/Pay/Pay/P.swift"
rr_run "$D"
! rr_has '^App\. ' && ok "r5-7 a framework Xcode project stays with the app that links it" || bad "r5-7 a framework Xcode project stays with the app that links it (rc=$RC)"
rm -rf "$D"
# R6 persona round 2
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
# R6-1 a message quote left open across lines never hides the submit that bash runs
rr_hook "git commit -m \"a
git commit -m \" ; $FL deliver ; echo \"
\"" "$D"
[ "$RC" -eq 2 ] && ok "r6-1 a multi-line quoted message never hides a submit" || bad "r6-1 a multi-line quoted message never hides a submit (rc=$RC)"
rr_hook "gh pr create -b \"x
\" ; $FL deliver" "$D"
[ "$RC" -eq 2 ] && ok "r6-1b a gh body across lines never hides a submit" || bad "r6-1b a gh body across lines never hides a submit (rc=$RC)"
rm -rf "$D"
# R6-2 a /* that never closes was a misread string, so the code after it still counts
D="$(mk_rr_ios '' 'import AVFoundation
let s = "x"
/* stray opener inside what was really a string
let dev = AVCaptureDevice.default(for: .video)')"
rr_hook "$FL deliver" "$D"
[ "$RC" -eq 2 ] && ok "r6-2 an unclosed block comment never hides a camera call" || bad "r6-2 an unclosed block comment never hides a camera call (rc=$RC)"
rm -rf "$D"
# R6-3 a camera mention in a closed block comment counts, as in 1.0.0
D="$(mk_rr_ios '' 'import Foundation
/* AVCaptureDevice.default(for: .video)
*/
let s = "x"')"
rr_hook "$FL deliver" "$D"
rr_has 'NSCameraUsageDescription' && ok "r6-3 a camera mention in a block comment counts, as in 1.0.0" || bad "r6-3 a camera mention in a block comment counts, as in 1.0.0 (rc=$RC)"
rm -rf "$D"
# R7
# R7-1 a C# verbatim string, a Rust string holding /*, and a mid-line // never hide a camera call
D="$(mk_rr_ios '' 'let s = "x"')"
printf '%s\n' 'var path = @"C:\"; var q = " // "; var camera = AVCaptureDevice.GetDefaultDevice(AVMediaTypes.Video);' > "$D/App/Cam.cs"
rr_hook "$FL deliver" "$D"
[ "$RC" -eq 2 ] && ok "r7-1a a C# verbatim string never hides a camera call" || bad "r7-1a a C# verbatim string never hides a camera call (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'let s = "x"')"
printf '%s\n' 'let s = "a' '/* b";' 'let camera = unsafe { AVCaptureDevice::defaultDeviceWithMediaType(AVMediaTypeVideo) };' '/* end */' > "$D/App/cam.rs"
rr_hook "$FL deliver" "$D"
[ "$RC" -eq 2 ] && ok "r7-1b a Rust string holding /* never hides a camera call" || bad "r7-1b a Rust string holding /* never hides a camera call (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'import AVFoundation
let q = "a" ; _ = 1 // b ; let dev = AVCaptureDevice.default(for: .video)')"
rr_hook "$FL deliver" "$D"
[ "$RC" -eq 2 ] && ok "r7-1c code after a mid-line // still counts, as on main" || bad "r7-1c code after a mid-line // still counts, as on main (rc=$RC)"
rm -rf "$D"
# R7-2 a later web workspace build never masks an earlier root submit script
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
mkdir -p "$D/apps/web"
printf '{"name":"root","scripts":{"ship":"eas submit -p ios"}}' > "$D/package.json"
printf '{"name":"web","scripts":{"build":"vercel deploy"}}' > "$D/apps/web/package.json"
rr_hook "npm run ship && yarn workspace web build" "$D"
[ "$RC" -eq 2 ] && ok "r7-2 every runner in the command is read" || bad "r7-2 every runner in the command is read (rc=$RC)"
# R7-2b runner shorthands that name a script without run
for c in "bun ship" "turbo ship" "nx run-many -t ship" "nx affected --target=ship" "pnpm -r ship"; do
  rr_hook "$c" "$D"
  [ "$RC" -eq 2 ] && ok "r7-2b scanned. $c" || bad "r7-2b scanned. $c (rc=$RC)"
done
rm -rf "$D"
# R7-3 git beside an Android build can run a configured helper, so the Apple checks stay on
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
for c in "$GW && git diff --no-index --ext-diff /dev/null README.md" "$GW && git status"; do
  rr_hook "$c" "$D"
  [ "$RC" -eq 2 ] && ! rr_has 'Command targets Android only' && ok "r7-3 Apple checks stay on. $c" || bad "r7-3 Apple checks stay on. $c (rc=$RC)"
done
# R7-5 Kiro runs PowerShell through execute_pwsh
OUT="$(python3 -c 'import json,sys; print(json.dumps({"hook_event_name":"preToolUse","tool_name":"execute_pwsh","tool_input":{"command":sys.argv[1]}}))' "$FL deliver" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && ok "r7-5 a Kiro execute_pwsh submit is checked" || bad "r7-5 a Kiro execute_pwsh submit is checked (rc=$RC)"
rm -rf "$D"
# R7-4 a brownfield native host that embeds React Native stays in the root scan, so its OTA updater is still reported
D="$(mktemp -d)"; mkdir -p "$D/ios/Main.xcodeproj" "$D/ios/Main" "$D/Native/Native.xcodeproj"
printf '{"name":"r","dependencies":{"react-native":"0.76.0"}}' > "$D/package.json"
printf '{"name":"r","displayName":"R"}' > "$D/app.json"
printf 'productType = "com.apple.product-type.application";\n' > "$D/ios/Main.xcodeproj/project.pbxproj"
printf 'productType = "com.apple.product-type.application";\n' > "$D/Native/Native.xcodeproj/project.pbxproj"
printf '<plist><dict></dict></plist>' > "$D/ios/Main/Info.plist"
printf '<plist><dict></dict></plist>' > "$D/Native/Info.plist"
printf 'let url = CodePush.bundleURL()\n' > "$D/Native/Entry.swift"
rr_run "$D"
rr_has 'RN-OTA-UNDECLARED' && ok "r7-4 a brownfield host keeps the React Native checks" || bad "r7-4 a brownfield host keeps the React Native checks (rc=$RC)"
rm -rf "$D"
# R8
# R8-1 a multi-line Rust string holding /* and quotes never hides a camera call
D="$(mk_rr_ios '' 'let s = "x"')"
printf '%s\n' 'let pattern = "first' '/* \"quoted\"' 'last";' 'let camera = unsafe {' '    AVCaptureDevice::defaultDeviceWithMediaType(AVMediaTypeVideo)' '};' '/* end */' > "$D/App/cam.rs"
rr_hook "$FL deliver" "$D"
[ "$RC" -eq 2 ] && ok "r8-1 a multi-line string holding /* never hides a camera call" || bad "r8-1 a multi-line string holding /* never hides a camera call (rc=$RC)"
rm -rf "$D"
# R8-2 JSX text holding // never hides the deletion handler after it
D="$(mk_rr_ios '' 'class A { func signIn() {} }')"
printf '%s\n' 'export const S = () => <View><Text>a // b</Text><Button onPress={deleteAccount} /></View>;' > "$D/App/Settings.tsx"
rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "r8-2 JSX text holding // keeps the handler after it" || bad "r8-2 JSX text holding // keeps the handler after it (rc=$RC)"
rm -rf "$D"
# R8-3 an Objective-C Capacitor host is brownfield and stays in the root scan
D="$(mktemp -d)"; mkdir -p "$D/ios/Main.xcodeproj" "$D/ios/Main" "$D/Native/Native.xcodeproj"
printf '{"name":"r","dependencies":{"@capacitor/core":"6.0.0"}}' > "$D/package.json"
printf 'export default { appId: "a.b" };\n' > "$D/capacitor.config.ts"
printf 'productType = "com.apple.product-type.application";\n' > "$D/ios/Main.xcodeproj/project.pbxproj"
printf 'productType = "com.apple.product-type.application";\n' > "$D/Native/Native.xcodeproj/project.pbxproj"
printf '<plist><dict></dict></plist>' > "$D/ios/Main/Info.plist"
printf '<plist><dict></dict></plist>' > "$D/Native/Info.plist"
printf '#import <Capacitor/Capacitor.h>\n@interface H : CAPBridgeViewController\n@end\n@implementation H { UIWebView *old; }\n@end\n' > "$D/Native/Host.m"
rr_run "$D"
rr_has 'IONIC-UIWEBVIEW-DEPRECATED' && ok "r8-3 an Objective-C Capacitor host keeps the Ionic checks" || bad "r8-3 an Objective-C Capacitor host keeps the Ionic checks (rc=$RC)"
rm -rf "$D"
# R8-4 a quoted folder holding a ; is never split into two commands
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
mkdir -p "$D/apps/a;b"; printf '{"name":"ab","scripts":{"ship":"eas submit -p ios"}}' > "$D/apps/a;b/package.json"
rr_hook "npm --prefix \"apps/a;b\" run ship" "$D"
[ "$RC" -eq 2 ] && ok "r8-4 a quoted folder with ; still finds the script" || bad "r8-4 a quoted folder with ; still finds the script (rc=$RC)"
# R8-5 a script defined only in a child package, reached by nx, bun or several filters
mkdir -p "$D/apps/mobile" "$D/apps/web"
printf '{"name":"@acme/mobile","scripts":{"ship":"eas submit -p ios"}}' > "$D/apps/mobile/package.json"
printf '{"name":"@acme/web","scripts":{"ship":"vercel deploy"}}' > "$D/apps/web/package.json"
for c in "nx ship mobile" "nx affected --target=ship" "bun run --filter @acme/mobile ship" "pnpm --filter @acme/mobile --filter @acme/web ship"; do
  rr_hook "$c" "$D"
  [ "$RC" -eq 2 ] && ok "r8-5 scanned. $c" || bad "r8-5 scanned. $c (rc=$RC)"
done
rm -rf "$D"
# R9
# R9-1 a pointer write led by * and a line with code after a leading /* note */ are code
D="$(mk_rr_ios '' 'let s = "x"')"
printf '%s\n' 'void f(void **out) {' '*out = (__bridge void *)[AVCaptureDevice defaultDeviceWithMediaType:AVMediaTypeVideo];' '}' > "$D/App/P.m"
rr_hook "$FL deliver" "$D"
[ "$RC" -eq 2 ] && ok "r9-1a a pointer write led by * is code" || bad "r9-1a a pointer write led by * is code (rc=$RC)"
rm -rf "$D"
D="$(mk_rr_ios '' 'let s = "x"')"
printf '%s\n' '/* note */ AVCaptureDevice *device = [AVCaptureDevice defaultDeviceWithMediaType:AVMediaTypeVideo]; NSString *s = @"*/";' > "$D/App/Q.m"
rr_hook "$FL deliver" "$D"
[ "$RC" -eq 2 ] && ok "r9-1b code after a leading /* note */ counts" || bad "r9-1b code after a leading /* note */ counts (rc=$RC)"
rm -rf "$D"
# R9-2 a // inside a string never hides the deletion call after it
D="$(mk_rr_ios '' 'class A { func signIn() {} }')"
printf '%s\n' 'const s = " // x "; deleteAccount();' > "$D/App/del.js"
rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "r9-2 a // inside a string keeps the deletion after it" || bad "r9-2 a // inside a string keeps the deletion after it (rc=$RC)"
rm -rf "$D"
# R9-3 a runner inside $( ) never masks the outer submit script
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
mkdir -p "$D/apps/web"
printf '{"name":"root","scripts":{"ship":"eas submit -p ios"}}' > "$D/package.json"
printf '{"name":"web","scripts":{"args":"printf x"}}' > "$D/apps/web/package.json"
rr_hook "npm run ship -- \"\$(yarn workspace web args)\"" "$D"
[ "$RC" -eq 2 ] && ok "r9-3 a nested runner never masks the outer submit" || bad "r9-3 a nested runner never masks the outer submit (rc=$RC)"
rm -rf "$D"
# R9-4 a native host that imports Cordova under a Capacitor root is brownfield and keeps the Ionic checks
D="$(mktemp -d)"; mkdir -p "$D/ios/Main.xcodeproj" "$D/ios/Main" "$D/Native/Native.xcodeproj"
printf '{"name":"r","dependencies":{"@capacitor/core":"6.0.0","cordova-plugin-x":"1.0.0"}}' > "$D/package.json"
printf 'export default { appId: "a.b" };\n' > "$D/capacitor.config.ts"
printf 'productType = "com.apple.product-type.application";\n' > "$D/ios/Main.xcodeproj/project.pbxproj"
printf 'productType = "com.apple.product-type.application";\n' > "$D/Native/Native.xcodeproj/project.pbxproj"
printf '<plist><dict></dict></plist>' > "$D/ios/Main/Info.plist"
printf '<plist><dict></dict></plist>' > "$D/Native/Info.plist"
printf '#import <Cordova/CDV.h>\nUIWebView *webView;\n' > "$D/Native/Host.m"
rr_run "$D"
rr_has 'IONIC-UIWEBVIEW-DEPRECATED' && ok "r9-4 a Cordova host keeps the Ionic checks" || bad "r9-4 a Cordova host keeps the Ionic checks (rc=$RC)"
rm -rf "$D"
# R10
# R10-1 a spaced pointer write and code after a closing */ count as triggers
for src in '* out = [AVCaptureDevice defaultDeviceWithMediaType:AVMediaTypeVideo];' ' */ AVCaptureDevice *device = [AVCaptureDevice defaultDeviceWithMediaType:AVMediaTypeVideo];'; do
  D="$(mk_rr_ios '' 'let s = "x"')"
  printf '%s\n' "$src" > "$D/App/R.m"
  rr_hook "$FL deliver" "$D"
  [ "$RC" -eq 2 ] && ok "r10-1 the camera call counts. $src" || bad "r10-1 the camera call counts. $src (rc=$RC)"
  rm -rf "$D"
done
# R10-2 runner text inside an argument never hides the outer npm script
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
mkdir -p "$D/apps/web"
printf '{"name":"root","scripts":{"ship":"eas submit -p ios"}}' > "$D/package.json"
printf '{"name":"web","scripts":{"args":"printf x"}}' > "$D/apps/web/package.json"
rr_hook "npm run ship -- --path=\"yarn workspace web args.ipa\"" "$D"
[ "$RC" -eq 2 ] && ok "r10-2 runner text in an argument never hides the npm script" || bad "r10-2 runner text in an argument never hides the npm script (rc=$RC)"
rm -rf "$D"
# R10-3 a Swift host that imports Cordova stays in the root scan
D="$(mktemp -d)"; mkdir -p "$D/ios/Main.xcodeproj" "$D/ios/Main" "$D/Native/Native.xcodeproj"
printf '{"name":"r","dependencies":{"@capacitor/core":"6.0.0"}}' > "$D/package.json"
printf 'export default { appId: "a.b" };\n' > "$D/capacitor.config.ts"
printf 'productType = "com.apple.product-type.application";\n' > "$D/ios/Main.xcodeproj/project.pbxproj"
printf 'productType = "com.apple.product-type.application";\n' > "$D/Native/Native.xcodeproj/project.pbxproj"
printf '<plist><dict></dict></plist>' > "$D/ios/Main/Info.plist"
printf '<plist><dict></dict></plist>' > "$D/Native/Info.plist"
printf 'import Cordova\nclass AppDelegate: CDVAppDelegate { var legacy: UIWebView? }\n' > "$D/Native/AppDelegate.swift"
rr_run "$D"
rr_has 'IONIC-UIWEBVIEW-DEPRECATED' && ok "r10-3 a Swift Cordova host keeps the Ionic checks" || bad "r10-3 a Swift Cordova host keeps the Ionic checks (rc=$RC)"
rm -rf "$D"
# R10-4 a // inside a single-quoted string keeps the deletion after it
D="$(mk_rr_ios '' 'class A { func signIn() {} }')"
printf '%s\n' "const s = ' // x '; deleteAccount();" > "$D/App/del.js"
rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "r10-4 a // in a single-quoted string keeps the deletion" || bad "r10-4 a // in a single-quoted string keeps the deletion (rc=$RC)"
rm -rf "$D"
# R7-6 a purpose key in an XcodeGen include, an Nx project.json, a Tuist helper or a Cordova config.xml counts
for f in targets/App.yml project.json Tuist/ProjectDescriptionHelpers/Info.swift config.xml; do
  D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
  mkdir -p "$D/$(dirname "$f")"; printf 'NSCameraUsageDescription Scan receipts\n' > "$D/$f"
  rr_hook "$FL deliver" "$D"
  ! rr_has 'NSCameraUsageDescription' && ok "r7-6 a camera key in $f counts" || bad "r7-6 a camera key in $f counts (rc=$RC)"
  rm -rf "$D"
done

# R11
# R11-1 triggers read every line raw, as in 1.0.0, so a // line holding a live Swift interpolation still counts
D="$(mk_rr_ios '' 'import AVFoundation
let message = """
// \(AVCaptureDevice.requestAccess(for: .video, completionHandler: { _ in }))
"""')"
rr_hook "$FL deliver" "$D"
rr_has 'NSCameraUsageDescription' && [ "$RC" -eq 2 ] && ok "r11-1 a // line holding an interpolation still triggers" || bad "r11-1 a // line holding an interpolation still triggers (rc=$RC)"
rm -rf "$D"
# R11-2 an RCTAppDelegate host stays in the root scan and keeps the React Native checks
D="$(mktemp -d)"; mkdir -p "$D/ios/Main.xcodeproj" "$D/ios/Main" "$D/Native/Native.xcodeproj" "$D/Native/js"
printf '{"name":"r","dependencies":{"expo":"51.0.0","react-native":"0.74.0"}}' > "$D/package.json"
printf 'module.exports = { name: "r" };\n' > "$D/app.config.js"
printf 'productType = "com.apple.product-type.application";\n' > "$D/ios/Main.xcodeproj/project.pbxproj"
printf 'productType = "com.apple.product-type.application";\n' > "$D/Native/Native.xcodeproj/project.pbxproj"
printf '<plist><dict></dict></plist>' > "$D/ios/Main/Info.plist"
printf '<plist><dict></dict></plist>' > "$D/Native/Info.plist"
printf 'import React_RCTAppDelegate\nclass AppDelegate: RCTAppDelegate {}\n' > "$D/Native/Host.swift"
printf '{"name":"native-js","dependencies":{"@react-native-async-storage/async-storage":"2"}}' > "$D/Native/js/package.json"
printf "import AsyncStorage from '@react-native-async-storage/async-storage';\nAsyncStorage.getItem('x');\n" > "$D/Native/js/storage.js"
rr_run "$D"
rr_has 'RN-PRIVACY-MANIFEST-MISSING' && ok "r11-2 an RCTAppDelegate host keeps the React Native checks" || bad "r11-2 an RCTAppDelegate host keeps the React Native checks (rc=$RC)"
rm -rf "$D"
# R11-3 a zsh =(...) substitution is executable, so a commit message and a safe command lose their pass
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
mkdir -p "$D/scripts"; printf '%s deliver\n' "$FL" > "$D/scripts/up.sh"
rr_hook "git commit -m \"$FL deliver\" =(sh scripts/up.sh)" "$D"
[ "$RC" -eq 2 ] && ok "r11-3 a zsh =() beside a commit message still scans" || bad "r11-3 a zsh =() beside a commit message still scans (rc=$RC)"
rr_hook "./gradlew bundleRelease && echo =(sh scripts/up.sh)" "$D"
rr_has 'NSCameraUsageDescription' && ok "r11-3 a zsh =() beside an Android build keeps the Apple checks" || bad "r11-3 a zsh =() beside an Android build keeps the Apple checks (rc=$RC)"
rm -rf "$D"
# R11-4 a /* ... */ pair inside quoted strings never removes the code between them
D="$(mk_rr_ios '' 'class A { func signIn() {} }')"
printf '%s\n' "signIn();" "const s = ' /* '; deleteAccount(); const end = ' */ ';" > "$D/App/del.js"
rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "r11-4 quoted block markers keep the deletion between them" || bad "r11-4 quoted block markers keep the deletion between them (rc=$RC)"
rm -rf "$D"
# R12
# R12-1 an Android word inside a quoted lane parameter is text, so an iOS lane keeps the Apple checks
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
mkdir -p "$D/fastlane"
UP="upload_to_""testflight"
printf 'lane :beta do |options|\n  %s(changelog: options[:notes])\nend\n' "$UP" > "$D/fastlane/Fastfile"
rr_hook "$FL beta notes:\"test -p android\"" "$D"
rr_has 'NSCameraUsageDescription' && [ "$RC" -eq 2 ] && ok "r12-1 a quoted -p android in a lane parameter keeps the Apple checks" || bad "r12-1 a quoted -p android in a lane parameter keeps the Apple checks (rc=$RC)"
rr_hook "$FL beta notes:'flutter build appbundle'" "$D"
rr_has 'NSCameraUsageDescription' && ok "r12-1 a single-quoted Android build in a parameter keeps the Apple checks" || bad "r12-1 a single-quoted Android build in a parameter keeps the Apple checks (rc=$RC)"
rm -rf "$D"
# R12-1b a plain Android release command still stays Android only
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
rr_hook "./gradlew bundleRelease" "$D"
! rr_has 'NSCameraUsageDescription' && ok "r12-1b a plain Android build still skips the Apple checks" || bad "r12-1b a plain Android build still skips the Apple checks (rc=$RC)"
rm -rf "$D"
# R13
# R13-1 a harmless echo, a comment or a second line naming Android never vouches for an iOS lane
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
mkdir -p "$D/fastlane"
UP="upload_to_""testflight"
printf 'lane :beta do |options|\n  %s(changelog: options[:notes])\nend\n' "$UP" > "$D/fastlane/Fastfile"
for c in "$FL beta notes:\"test -p android\"; echo -p android" "$FL beta notes:\"test -p android\" # -p android" "$FL beta notes:\"x -p android\" && ./gradlew bundleRelease"; do
  rr_hook "$c" "$D"
  rr_has 'NSCameraUsageDescription' && ok "r13-1 the iOS lane keeps the Apple checks. $c" || bad "r13-1 the iOS lane keeps the Apple checks. $c (rc=$RC)"
done
rm -rf "$D"
# R13-2 a host using React's surface view, or an Android React activity, stays in the root scan
for host in 'import React
let v = RCTSurfaceHostingProxyRootView(bridge: b, moduleName: "x")' 'class MainActivity : ReactActivity() {}'; do
  D="$(mktemp -d)"; mkdir -p "$D/ios/App.xcodeproj" "$D/ios/App" "$D/Native/Host.xcodeproj"
  printf '{"name":"r","dependencies":{"react-native":"0.74.0"}}' > "$D/package.json"
  printf 'productType = "com.apple.product-type.application";\n' > "$D/ios/App.xcodeproj/project.pbxproj"
  printf 'productType = "com.apple.product-type.application";\n' > "$D/Native/Host.xcodeproj/project.pbxproj"
  printf '<plist><dict></dict></plist>' > "$D/ios/App/Info.plist"
  printf '<plist><dict></dict></plist>' > "$D/Native/Info.plist"
  printf '%s\n' "$host" > "$D/Native/Host.swift"
  printf 'AsyncStorage.getItem("theme");\n' > "$D/Native/Feature.ts"
  rr_run "$D"
  rr_has 'RN-PRIVACY-MANIFEST-MISSING' && ok "r13-2 a React host keeps the React Native checks. ${host%%$'\n'*}" || bad "r13-2 a React host keeps the React Native checks. ${host%%$'\n'*} (rc=$RC)"
  rm -rf "$D"
done
# R14
# R14-1 a quoted lane name, a quoted variable or a quoted fastlane still counts as an iOS submit beside an Android one
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
mkdir -p "$D/fastlane"
UP="upload_to_""testflight"
printf 'lane :beta do |options|\n  %s(changelog: options[:notes])\nend\n' "$UP" > "$D/fastlane/Fastfile"
EA="eas"" submit"
for c in "$FL \"beta\" notes:\"test -p android\"; $EA -p android" "$FL \"\$LANE\" notes:x; $EA -p android" "\"$FL\" beta; $EA -p android"; do
  rr_hook "$c" "$D"
  rr_has 'NSCameraUsageDescription' && ok "r14-1 the iOS submit keeps the Apple checks. $c" || bad "r14-1 the iOS submit keeps the Apple checks. $c (rc=$RC)"
done
rr_hook "$EA -p android && echo done" "$D"
rr_has 'NSCameraUsageDescription' && ok "r14-1b a -p android submit beside a harmless echo keeps the Apple checks, as in 1.0.0" || bad "r14-1b a -p android submit beside a harmless echo keeps the Apple checks, as in 1.0.0 (rc=$RC)"
rm -rf "$D"
# R14-2 a native app split off a framework root keeps that root's framework checks
D="$(mktemp -d)"; mkdir -p "$D/ios/App.xcodeproj" "$D/ios/App" "$D/Native/Legacy.xcodeproj"
printf '{"name":"r","dependencies":{"@capacitor/core":"6.0.0"}}' > "$D/package.json"
printf 'export default { appId: "a.b" };\n' > "$D/capacitor.config.ts"
printf 'productType = "com.apple.product-type.application";\n' > "$D/ios/App.xcodeproj/project.pbxproj"
printf 'productType = "com.apple.product-type.application";\n' > "$D/Native/Legacy.xcodeproj/project.pbxproj"
printf '<plist><dict></dict></plist>' > "$D/ios/App/Info.plist"
printf '<plist><dict></dict></plist>' > "$D/Native/Info.plist"
printf 'import UIKit\nvar legacy: UIWebView?\n' > "$D/Native/Legacy.swift"
rr_run "$D"
rr_has 'IONIC-UIWEBVIEW-DEPRECATED' && ok "r14-2 a split native app keeps the root framework checks" || bad "r14-2 a split native app keeps the root framework checks (rc=$RC)"
rm -rf "$D"
# R15
# R15-1 a wrapped Apple submit never borrows an Android flag from a harmless command, Android only needs main's rule too
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
printf '{"name":"r","scripts":{"ship":"%s deliver"}}' "$FL" > "$D/package.json"
rr_hook "npm run ship; echo -p android" "$D"
rr_has 'NSCameraUsageDescription' && ok "r15-1 a wrapped Apple submit keeps the Apple checks beside echo -p android" || bad "r15-1 a wrapped Apple submit keeps the Apple checks beside echo -p android (rc=$RC)"
rm -rf "$D"
# R15-2 a framework marker inside a split native app still counts for the root it was pooled with
D="$(mktemp -d)"; mkdir -p "$D/ios/App.xcodeproj" "$D/Native/Native.xcodeproj"
printf '{"expo":{"name":"root"}}' > "$D/app.json"
printf '{"name":"r","dependencies":{"react-native":"0.74.0"}}' > "$D/package.json"
printf 'productType = "com.apple.product-type.application";\n' > "$D/ios/App.xcodeproj/project.pbxproj"
printf 'productType = "com.apple.product-type.application";\n' > "$D/Native/Native.xcodeproj/project.pbxproj"
printf '<plist><dict></dict></plist>' > "$D/ios/Info.plist"
printf 'import UIKit\nvar legacy: UIWebView?\n' > "$D/ios/Legacy.swift"
printf '<plist><dict></dict></plist>' > "$D/Native/Info.plist"
printf '<widget id="com.acme.native"/>\n' > "$D/Native/config.xml"
rr_run "$D"
rr_has 'IONIC-UIWEBVIEW-DEPRECATED' && ok "r15-2 a framework marker in a split native app still counts for the root" || bad "r15-2 a framework marker in a split native app still counts for the root (rc=$RC)"
rm -rf "$D"
# R16
# R16-1 a wrapped Apple submit never borrows an Android flag from an echo beside it
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
printf '{"name":"r","scripts":{"ship":"%s deliver"}}' "$FL" > "$D/package.json"
for c in "npm run ship; echo --platform android" "npm run ship && echo build apk"; do
  rr_hook "$c" "$D"
  rr_has 'NSCameraUsageDescription' && ok "r16-1 a wrapped Apple submit keeps the Apple checks. $c" || bad "r16-1 a wrapped Apple submit keeps the Apple checks. $c (rc=$RC)"
done
rm -rf "$D"
# R16-2 a wrapped submit that names Android itself stays Android only
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
BR="bundle""Release"
printf '{"name":"r","scripts":{"ship":"./gradlew %s"}}' "$BR" > "$D/package.json"
rr_hook "npm run ship -- --platform android" "$D"
rr_has 'Command targets Android only' && ok "r16-2 a wrapped submit naming Android itself stays Android only" || bad "r16-2 a wrapped submit naming Android itself stays Android only (rc=$RC)"
rm -rf "$D"
# R17
# R17-1 a submit quoted inside bash -c never takes an Android word from the outer arguments
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
UP="upload_to_""testflight"
mkdir -p "$D/fastlane"; printf 'lane :beta do\n  %s\nend\n' "$UP" > "$D/fastlane/Fastfile"
rr_hook "bash -c '$FL beta' --platform android" "$D"
rr_has 'NSCameraUsageDescription' && ok "r17-1 a submit inside bash -c keeps the Apple checks beside outer Android arguments" || bad "r17-1 a submit inside bash -c keeps the Apple checks beside outer Android arguments (rc=$RC)"
rm -rf "$D"
# R17-2 evidence split between the root and a split native app still counts, scanned as one as in 1.0.0
D="$(mktemp -d)"; mkdir -p "$D/ios/App.xcodeproj" "$D/Shared" "$D/Native/Native.xcodeproj"
printf '{"expo":{"name":"root"}}' > "$D/app.json"
printf 'productType = "com.apple.product-type.application";\n' > "$D/ios/App.xcodeproj/project.pbxproj"
printf 'productType = "com.apple.product-type.application";\n' > "$D/Native/Native.xcodeproj/project.pbxproj"
printf '<plist><dict></dict></plist>' > "$D/ios/Info.plist"
printf '<plist><dict></dict></plist>' > "$D/Native/Info.plist"
printf 'let title = "Monthly subscription"\n' > "$D/Shared/Pricing.swift"
printf 'let cancel = "Call us to cancel"\n' > "$D/Native/Cancel.swift"
rr_run "$D"
rr_has 'BOTH-SUBSCRIPTION-HARD-CANCEL' && ok "r17-2 evidence split across a split native app still counts" || bad "r17-2 evidence split across a split native app still counts (rc=$RC)"
[ "$(grep -c 'BOTH-SUBSCRIPTION-HARD-CANCEL' <<<"$OUT")" -le 1 ] && ok "r17-2b the pooled pass never lists a finding twice" || bad "r17-2b the pooled pass never lists a finding twice"
rm -rf "$D"
# R18
# R18-1 a submit quoted inside any shell, by path or behind env or sudo, never takes the outer Android arguments
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
UP="upload_to_""testflight"
mkdir -p "$D/fastlane"; printf 'lane :beta do\n  %s\nend\n' "$UP" > "$D/fastlane/Fastfile"
for c in "/bin/bash -c '$FL beta' --platform android" "env bash -c '$FL beta' --platform android" "sudo sh -c '$FL beta' --platform android"; do
  rr_hook "$c" "$D"
  rr_has 'NSCameraUsageDescription' && ok "r18-1 a quoted submit keeps the Apple checks. $c" || bad "r18-1 a quoted submit keeps the Apple checks. $c (rc=$RC)"
done
rm -rf "$D"
# R18-2 an Nx target whose options carry an env object still names its submit command
D="$(mktemp -d)"; mkdir -p "$D/apps/x/App"
printf '{"name":"root","private":true,"workspaces":["apps/*"]}\n' > "$D/package.json"
printf '{"name":"x","targets":{"ship":{"executor":"nx:run-commands","options":{"env":{"NODE_ENV":"production"},"command":"%s deliver"}}}}\n' "$FL" > "$D/apps/x/project.json"
printf '<plist><dict></dict></plist>' > "$D/apps/x/App/Info.plist"; mkdir -p "$D/apps/x/App.xcodeproj"; printf 'X=1;\n' > "$D/apps/x/App.xcodeproj/project.pbxproj"
printf 'import AVFoundation\nlet d = AVCaptureDevice.default(for: .video)\n' > "$D/apps/x/App/A.swift"
rr_hook "nx run x:ship" "$D"
[ "$RC" -eq 2 ] && ok "r18-2 an Nx target with an env object is still a submit" || bad "r18-2 an Nx target with an env object is still a submit (rc=$RC)"
rm -rf "$D"
# R19 the guard itself on macOS bash 3.2, which reads the \001 separator as a quoting byte
if [ -x /bin/bash ] && grep -q 'version 3\.' <<<"$(/bin/bash --version 2>/dev/null)"; then
  D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
  EA="eas"" submit"
  OUT="$(python3 -c 'import json,sys; print(json.dumps({"tool_name":"Bash","tool_input":{"command":sys.argv[1]}}))' "$EA --platform android" | CLAUDE_PROJECT_DIR="$D" /bin/bash "$GUARD" 2>&1)"; RC=$?
  [ "$RC" -eq 0 ] && rr_has 'Command targets Android only' && ok "r19 bash 3.2 reads an Android submit as Android only" || bad "r19 bash 3.2 reads an Android submit as Android only (rc=$RC)"
  rm -rf "$D"
fi
# R20
# R20-1 a submit inside python -c or ruby -e never takes the outer Android arguments
D="$(mk_rr_ios '' 'import AVFoundation
let dev = AVCaptureDevice.default(for: .video)')"
UP="upload_to_""testflight"
mkdir -p "$D/fastlane"; printf 'lane :beta do\n  %s\nend\n' "$UP" > "$D/fastlane/Fastfile"
for c in "python3 -c '__import__(\"os\").system(\"$FL beta\")' --platform android" "ruby -e 'system(\"$FL beta\")' --platform android"; do
  rr_hook "$c" "$D"
  rr_has 'NSCameraUsageDescription' && ok "r20-1 a submit inside another program keeps the Apple checks. $c" || bad "r20-1 a submit inside another program keeps the Apple checks. $c (rc=$RC)"
done
rm -rf "$D"
# R20-2 code after a closing block comment on the same line still counts
D="$(mk_rr_ios '' 'class A { func signIn() {} }
/* Account settings action.
 */ func deleteAccount() { removeCurrentUserAndData() }')"
rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "r20-2 a deletion after a closing block comment still counts" || bad "r20-2 a deletion after a closing block comment still counts (rc=$RC)"
rm -rf "$D"
# R21
# R21-1 an exclusion-only pnpm filter reads every other package, so the submitting one is found
D="$(mktemp -d)"; mkdir -p "$D/apps/docs" "$D/apps/mobile/App"
printf '{"name":"root","private":true}\n' > "$D/package.json"
printf 'packages: ["apps/*"]\n' > "$D/pnpm-workspace.yaml"
printf '{"name":"@acme/docs","scripts":{"ship":"echo done"}}\n' > "$D/apps/docs/package.json"
printf '{"name":"@acme/mobile","scripts":{"ship":"%s deliver"}}\n' "$FL" > "$D/apps/mobile/package.json"
printf '<plist><dict></dict></plist>' > "$D/apps/mobile/App/Info.plist"; mkdir -p "$D/apps/mobile/App.xcodeproj"; printf 'X=1;\n' > "$D/apps/mobile/App.xcodeproj/project.pbxproj"
printf 'import AVFoundation\nlet d = AVCaptureDevice.default(for: .video)\n' > "$D/apps/mobile/App/A.swift"
rr_hook "pnpm --filter '!@acme/docs' run ship" "$D"
[ "$RC" -eq 2 ] && ok "r21-1 an exclusion-only pnpm filter still finds the submitting package" || bad "r21-1 an exclusion-only pnpm filter still finds the submitting package (rc=$RC)"
rm -rf "$D"
# R22
# R22-1 an escaped quote inside a string never hides a deletion written after it
D="$(mk_rr_ios '' 'let ready = true')"
printf '%s\n' 'signIn(); const s = "quote: \" // string"; function deleteAccount() { return api.deleteUser(); }' > "$D/App/account.js"
rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "r22-1 an escaped quote never hides a deletion after it" || bad "r22-1 an escaped quote never hides a deletion after it (rc=$RC)"
rm -rf "$D"
# R23
# R23-1 the pooled pass keeps a critical finding that shares its id with a high one already listed
D="$(mktemp -d)"; mkdir -p "$D/ios/Main.xcodeproj" "$D/android/app/src/main" "$D/androidRelease/src/main"
printf '{"name":"r","dependencies":{"react-native":"0.74.0"}}' > "$D/package.json"
printf 'productType = "com.apple.product-type.application";\n' > "$D/ios/Main.xcodeproj/project.pbxproj"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/Info.plist"
printf 'import Photos\nlet lib = PHPhotoLibrary.shared()\n' > "$D/Photo.swift"
printf "include ':app'\n" > "$D/android/settings.gradle"
printf "plugins { id 'com.android.application' }\n" > "$D/android/app/build.gradle"
printf '<manifest package="a.b"/>' > "$D/android/app/src/main/AndroidManifest.xml"
printf "plugins { id 'com.android.application' }\n" > "$D/androidRelease/build.gradle"
printf '<manifest package="a.c"/>' > "$D/androidRelease/src/main/AndroidManifest.xml"
printf 'import AVFoundation\nlet dev = AVCaptureDevice.default(for: .video)\n' > "$D/androidRelease/Camera.swift"
rr_hook "xcodebuild -project ios/Main.xcodeproj archive" "$D"
rr_has 'NSCameraUsageDescription' && ok "r23-1 the pooled pass keeps a critical finding beside a high one with the same id" || bad "r23-1 the pooled pass keeps a critical finding beside a high one with the same id (rc=$RC)"
rm -rf "$D"
# R23-2 a quote inside a JS regex literal never hides a deletion after it
D="$(mk_rr_ios '' 'let ready = true')"
printf '%s\n' 'signIn(); const r = /"/; const s = " // "; function deleteAccount() { return api.deleteUser(); }' > "$D/App/account.js"
rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "r23-2 a quote in a regex literal never hides a deletion" || bad "r23-2 a quote in a regex literal never hides a deletion (rc=$RC)"
rm -rf "$D"
# R24
# R24-1 a JS regex literal holding a quote and a space never hides a deletion after it
D="$(mk_rr_ios '' 'let ready = true')"
printf '%s\n' 'signIn(); const r = /" /; const s = " // "; function deleteAccount() { return api.deleteUser(); }' > "$D/App/account.js"
rr_run "$D"
! rr_has 'NO-ACCOUNT-DELETION' && ok "r24-1 a regex literal with a space never hides a deletion" || bad "r24-1 a regex literal with a space never hides a deletion (rc=$RC)"
rm -rf "$D"
# R25
# R25-1 removing an inline comment never joins two words into deletion evidence
D="$(mk_rr_ios '' 'let ready = true')"
printf '%s\n' 'extern void sendSignup(void);' 'void createAccount(void) { sendSignup(); }' 'typedef int account;' 'account /* cache */deletion = 0;' > "$D/App/Account.m"
rr_run "$D"
rr_has 'NO-ACCOUNT-DELETION' && ok "r25-1 a removed comment never manufactures deletion evidence" || bad "r25-1 a removed comment never manufactures deletion evidence (rc=$RC)"
rm -rf "$D"
# R25-2 a regex literal after && or return never hides a deletion after it
for js in 'signIn(); const r = true && /"/; const s = " // "; function deleteAccount() { return api.deleteUser(); }' \
          'signIn(); function f() { return /"/; } const s = " // "; function deleteAccount() { return api.deleteUser(); }'; do
  D="$(mk_rr_ios '' 'let ready = true')"
  printf '%s\n' "$js" > "$D/App/account.js"
  rr_run "$D"
  ! rr_has 'NO-ACCOUNT-DELETION' && ok "r25-2 a regex literal after an operator never hides a deletion" || bad "r25-2 a regex literal after an operator never hides a deletion (rc=$RC)"
  rm -rf "$D"
done
# R26 Qwen round 24. a regex literal after + - * < > never hides a deletion after it
for op in '+' '-' '*' '>' '<' '%'; do
  D="$(mk_rr_ios '' 'let ready = true')"
  printf '%s\n' "var a = 1; signIn(); const x = a $op /\"/; const s = \" // \"; function deleteAccount() { return api.deleteUser(); }" > "$D/App/account.js"
  rr_run "$D"
  ! rr_has 'NO-ACCOUNT-DELETION' && ok "r26 a regex literal after $op never hides a deletion" || bad "r26 a regex literal after $op never hides a deletion (rc=$RC)"
  rm -rf "$D"
done
# App Store Connect CLIs that upload or submit for review (Helm, asc, Codemagic CLI tools).
D="$(mk_ios_bad)"
n=0
for c in 'helm-asc apps 123 builds upload --platform iOS --file a.ipa --submit' '/Applications/Helm.app/Contents/Helpers/helm-asc apps 1 builds upload --file a.ipa' 'helm-asc apps 1 versions 2 --submit' 'asc builds upload --file a.ipa' 'asc submissions create --app 1' 'app-store-connect publish --path a.ipa'; do
  n=$((n+1)); RC="$(hook_rc "$c" "$D")"
  [ "$RC" = "2" ] && ok "asc-$n blocked. $c" || bad "asc-$n blocked. $c (rc=$RC)"
done
for c in 'helm-asc apps list' 'helm-asc apps 1 builds list' 'asc apps list' 'brew install asc' 'echo "helm-asc builds upload"' 'app-store-connect fetch-signing-files com.x'; do
  n=$((n+1)); RC="$(hook_rc "$c" "$D")"
  [ "$RC" = "0" ] && ok "asc-$n silent. $c" || bad "asc-$n silent. $c (rc=$RC)"
done
rm -rf "$D"
# Gap sweep 2026-11-15. iOS 13 floor, IPv6 (2.5.5), HealthKit and iCloud (5.1.3), debuggable, specialUse, 64-bit ABI.
gs_ios() {  # $1 extra file name relative to App, $2 its content
  local d; d="$(mk_rr_ios '' 'let ready = true')"
  printf '%s\n' "$2" > "$d/App/$1"
  echo "$d"
}
gs_check() {  # $1 label, $2 dir, $3 id, $4 expect present (1) or absent (0)
  rr_run "$2"
  if [ "$4" = "1" ]; then
    rr_has "$3" && ok "gs $1" || bad "gs $1 (rc=$RC)"
  else
    ! rr_has "$3" && ok "gs $1" || bad "gs $1 (rc=$RC)"
  fi
  rm -rf "$2"
}
mkdir_proj() {  # one app build configuration carrying $2
  mkdir -p "$1/App.xcodeproj"
  printf '{\n\t\tA1 = {\n\t\t\tisa = XCBuildConfiguration;\n\t\t\tbuildSettings = {\n\t\t\t\t%s\n\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = com.x.app;\n\t\t\t};\n\t\t\tname = Release;\n\t\t};\n}\n' "$2" > "$1/App.xcodeproj/project.pbxproj"
}

D="$(gs_ios ok.swift 'let a = 1')"; mkdir_proj "$D" 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;'
gs_check "ios13-1 a 12.0 deployment target is flagged" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 1
D="$(gs_ios ok.swift 'let a = 1')"; printf "platform :ios, '11.0'\n" > "$D/Podfile"
gs_check "ios13-2 a Podfile platform 11.0 is flagged" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 1
D="$(gs_ios ok.swift 'let a = 1')"; mkdir_proj "$D" 'IPHONEOS_DEPLOYMENT_TARGET = 13.0;'
gs_check "ios13-3 a 13.0 target stays silent" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 0
D="$(gs_ios ok.swift 'let a = 1')"; mkdir_proj "$D" 'IPHONEOS_DEPLOYMENT_TARGET = 17.0;'
gs_check "ios13-4 a 17.0 target stays silent (no 1x prefix match)" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 0

D="$(gs_ios Net.m 'in_addr_t a = inet_addr("10.0.0.1");')"
gs_check "ipv6-1 inet_addr is flagged" "$D" 'APPLE-2.5.5-IPV4-ONLY-NETWORKING' 1
D="$(gs_ios Net.swift 'let r = getaddrinfo(host, nil, &hints, &res)')"
gs_check "ipv6-2 getaddrinfo stays silent" "$D" 'APPLE-2.5.5-IPV4-ONLY-NETWORKING' 0
D="$(gs_ios Net.swift 'let my_inet_addr_label = "x"')"
gs_check "ipv6-3 a word containing inet_addr without a call stays silent" "$D" 'APPLE-2.5.5-IPV4-ONLY-NETWORKING' 0
# The SwiftUI and UIKit accessibility checks read Swift and Objective-C. Compose uses the same Image( and Button names.
D="$(gs_ios Card.kt 'Image(painter = logo, contentDescription = null)')"
gs_check "a11y-1 a Compose Image in Kotlin is not a SwiftUI Image" "$D" 'APPLE-ACCESSIBILITY-VOICEOVER' 0
D="$(gs_ios Logo.swift 'let logo = Image("logo")')"
gs_check "a11y-2 a SwiftUI Image without a label is flagged" "$D" 'APPLE-ACCESSIBILITY-VOICEOVER' 1
D="$(gs_ios Controls.h '@interface Controls : UIViewController @property(nonatomic,weak) IBOutlet UIButton *save; @end')"
gs_check "a11y-h an Objective-C header outlet stays an Apple source" "$D" 'APPLE-ACCESSIBILITY-HAPTICS' 1
D="$(gs_ios Card.kt 'Button(onClick = { save() }) { Text("Save") }')"
gs_check "a11y-3 a Compose Button in Kotlin is not a SwiftUI Button" "$D" 'APPLE-ACCESSIBILITY-HAPTICS' 0
D="$(gs_ios Save.swift 'let save = Button("Save") { store.save() }')"
gs_check "a11y-4 a SwiftUI Button without haptics is flagged" "$D" 'APPLE-ACCESSIBILITY-HAPTICS' 1
D="$(gs_ios Save.m 'UIButton *save = [UIButton buttonWithType:UIButtonTypeSystem];')"
gs_check "a11y-5 a UIKit button in Objective-C without haptics is flagged" "$D" 'APPLE-ACCESSIBILITY-HAPTICS' 1
D="$(gs_ios A.kt 'Image(painter = logo, contentDescription = null)')"; printf 'let logo = Image("logo")\n' > "$D/App/Z.swift"
rr_run "$D"
grep -q 'file\. App/Z\.swift:1' <<<"$(grep -A1 'APPLE-ACCESSIBILITY-VOICEOVER' <<<"$OUT")" && ok "gs a11y-6 the finding names the Swift file, not the Kotlin one" || bad "gs a11y-6 the finding names the Swift file, not the Kotlin one (rc=$RC)"
rm -rf "$D"

# Sign in with Apple in React Native and Expo apps. The JS libraries never name SignInWithApple or
# ASAuthorizationAppleIDProvider in app code, so the 4.8 check must also know their packages and calls.
mk_rn_social() {  # $1 = package.json dependencies, $2 = sign-in code
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/App" "$d/src"
  printf '<plist/>' > "$d/ios/App/Info.plist"
  printf '{"name":"t","dependencies":{"react-native":"0.80.0"%s}}\n' "$1" > "$d/package.json"
  printf 'import { GoogleSignIn } from "./google"\n%s\n' "$2" > "$d/src/signIn.ts"
  echo "$d"
}
D="$(mk_rn_social ',"@invertase/react-native-apple-authentication":"2.5.1"' 'const r = await appleAuth.performRequest({ requestedOperation: appleAuth.Operation.LOGIN })')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "siwa-1 React Native Sign in with Apple (react-native-apple-authentication) counts" || bad "siwa-1 React Native Sign in with Apple (react-native-apple-authentication) counts"
rm -rf "$D"
D="$(mk_rn_social ',"expo-apple-authentication":"7.2.0"' 'const c = await AppleAuthentication.signInAsync({ requestedScopes: [] })')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "siwa-2 Expo Sign in with Apple (expo-apple-authentication) counts" || bad "siwa-2 Expo Sign in with Apple (expo-apple-authentication) counts"
rm -rf "$D"
D="$(mk_rn_social '' 'export const signIn = () => GoogleSignIn.signIn()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "siwa-3 social login with no Sign in with Apple at all is still flagged" || bad "siwa-3 social login with no Sign in with Apple at all is still flagged"
rm -rf "$D"
# The package alone is not a login. Installed but unused, or used only in an Android file, is still flagged.
D="$(mk_rn_social ',"expo-apple-authentication":"7.2.0"' 'export const signIn = () => GoogleSignIn.signIn()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "siwa-4 the Apple package with no sign-in call is still flagged" || bad "siwa-4 the Apple package with no sign-in call is still flagged"
rm -rf "$D"
D="$(mk_rn_social ',"@invertase/react-native-apple-authentication":"2.5.1"' 'export const signIn = () => GoogleSignIn.signIn()')"
printf 'import { appleAuthAndroid } from "@invertase/react-native-apple-authentication"
export const a = () => appleAuthAndroid.signIn()
' > "$D/src/signIn.android.ts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "siwa-5 Apple sign-in used only on Android is still flagged" || bad "siwa-5 Apple sign-in used only on Android is still flagged"
rm -rf "$D"
D="$(mk_rn_social ',"@invertase/react-native-apple-authentication":"2.5.1"' 'export const signIn = () => GoogleSignIn.signIn()')"
printf 'import { AppleButton, appleAuthAndroid } from "@invertase/react-native-apple-authentication"\nexport const B = () => <AppleButton onPress={() => appleAuthAndroid.signIn()} />\n' > "$D/src/Login.android.tsx"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "siwa-6 an Android-only AppleButton is still flagged" || bad "siwa-6 an Android-only AppleButton is still flagged"
rm -rf "$D"
D="$(mk_rn_social ',"expo-apple-authentication":"7.2.0"' 'export const t = AppleAuthentication.AppleAuthenticationButtonType.SIGN_IN')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "siwa-7 the Expo button type enum alone is still flagged" || bad "siwa-7 the Expo button type enum alone is still flagged"
rm -rf "$D"
D="$(mk_rn_social ',"@invertase/react-native-apple-authentication":"2.5.1"' 'export const out = () => appleAuth.performRequest({ requestedOperation: appleAuth.Operation.LOGOUT })')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "siwa-8 an Apple logout request is still flagged" || bad "siwa-8 an Apple logout request is still flagged"
rm -rf "$D"
D="$(mk_rn_social ',"expo-apple-authentication":"7.2.0"' '// TODO implement AppleAuthentication.signInAsync()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "siwa-9 a sign-in call inside a comment is still flagged" || bad "siwa-9 a sign-in call inside a comment is still flagged"
rm -rf "$D"
D="$(mk_rn_social ',"expo-apple-authentication":"7.2.0"' 'export const B = () => <AppleAuthentication.AppleAuthenticationButton onPress={() => {}} />')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "siwa-10 a rendered Expo Apple button with no sign-in call is still flagged" || bad "siwa-10 a rendered Expo Apple button with no sign-in call is still flagged"
rm -rf "$D"
D="$(mk_rn_social ',"@invertase/react-native-apple-authentication":"2.5.1"' 'export const o = { requestedOperation: appleAuth.Operation.LOGIN }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "siwa-11 a LOGIN options object with no performRequest call is still flagged" || bad "siwa-11 a LOGIN options object with no performRequest call is still flagged"
rm -rf "$D"
D="$(mk_rn_social ',"expo-apple-authentication":"7.2.0"' '/* Legacy flow
AppleAuthentication.signInAsync()
*/')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "siwa-12 a sign-in call inside a block comment is still flagged" || bad "siwa-12 a sign-in call inside a block comment is still flagged"
rm -rf "$D"
D="$(mk_rn_social ',"@invertase/react-native-apple-authentication":"2.5.1"' 'const unused = { requestedOperation: appleAuth.Operation.LOGIN };
export const logout = () => appleAuth.performRequest({
  requestedOperation: appleAuth.Operation.LOGOUT
})')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "siwa-13 a LOGIN options object beside a LOGOUT request is still flagged" || bad "siwa-13 a LOGIN options object beside a LOGOUT request is still flagged"
rm -rf "$D"
D="$(mk_rn_social ',"@invertase/react-native-apple-authentication":"2.5.1"' 'export const login = () => appleAuth.performRequest({
  requestedOperation: appleAuth.Operation.LOGIN,
  requestedScopes: [appleAuth.Scope.EMAIL],
})')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "siwa-14 a multiline Invertase LOGIN request counts" || bad "siwa-14 a multiline Invertase LOGIN request counts"
rm -rf "$D"
# Issue #2378. @react-native-google-signin exports GoogleSignin, lower-case i. No GoogleSignIn import here.
mk_rn_gsi() {  # $1 = extra package.json dependencies, $2 = source, $3 = file name under src (signIn.ts)
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/App" "$d/src"
  printf '<plist/>' > "$d/ios/App/Info.plist"
  printf '{"name":"t","dependencies":{"react-native":"0.80.0","@react-native-google-signin/google-signin":"16.0.0"%s}}\n' "$1" > "$d/package.json"
  # An Invertase dependency comes with its ES import, as in a real app.
  case "$1" in
    *@invertase*) printf 'import { appleAuth } from "@invertase/react-native-apple-authentication";\n%s\n' "$2" > "$d/src/${3:-signIn.ts}" ;;
    *) printf '%s\n' "$2" > "$d/src/${3:-signIn.ts}" ;;
  esac
  echo "$d"
}
D="$(mk_rn_gsi ',"@invertase/react-native-apple-authentication":"2.5.1"' 'import { GoogleSignin } from "@react-native-google-signin/google-signin";
export const login = () => GoogleSignin.signIn();
export const apple = () => appleAuth.performRequest({ requestedOperation: appleAuth.Operation.LOGIN });')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "gsi-2 GoogleSignin with Invertase Sign in with Apple stays silent" || bad "gsi-2 GoogleSignin with Invertase Sign in with Apple stays silent"
rm -rf "$D"
D="$(mk_rn_gsi ',"expo-apple-authentication":"7.2.0"' 'import { GoogleSignin } from "@react-native-google-signin/google-signin";
export const login = () => GoogleSignin.signIn();
export const apple = () => AppleAuthentication.signInAsync({ requestedScopes: [] });')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "gsi-3 GoogleSignin with Expo Sign in with Apple stays silent" || bad "gsi-3 GoogleSignin with Expo Sign in with Apple stays silent"
rm -rf "$D"
D="$(mk_rn_gsi '' 'export const signIn = () => GoogleSignIn.signIn();')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "gsi-4 GoogleSignIn with a capital I is still flagged" || bad "gsi-4 GoogleSignIn with a capital I is still flagged"
rm -rf "$D"
D="$(mk_rn_gsi '' 'export const n = 1;')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "gsi-5 the google-signin package name alone stays silent" || bad "gsi-5 the google-signin package name alone stays silent"
rm -rf "$D"
gsi_case() {  # $1 label, $2 extra deps, $3 source, $4 expect present (1) or absent (0), $5 file name
  local d; d="$(mk_rn_gsi "$2" "$3" "${5:-}")"
  OUT="$(bash "$GUARD" "$d" 2>&1)"
  if [ "$4" = 1 ]; then rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "$1" || bad "$1"
  else rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-4.8-SOCIAL-LOGIN-ONLY' && ok "$1" || bad "$1"; fi
  rm -rf "$d"
}
gsi_case "gsi-6 GoogleSignin named only in a TODO comment stays silent" '' '// TODO integrate GoogleSignin
export const n = 1;' 0
gsi_case "gsi-7 an unused GoogleSignin import stays silent" '' 'import { GoogleSignin } from "@react-native-google-signin/google-signin";
export const n = 1;' 0
# A complete call in a comment or a string is not a call, whichever reader runs.
gsi_case "gsi-16 a complete GoogleSignin call in a line comment stays silent" '' '// GoogleSignin.signIn()
export const n = 1;' 0
gsi_case "gsi-17 a complete GoogleSignin call in a string stays silent" '' 'export const doc = "GoogleSignin.signIn()";' 0
# The Sign in with Apple side reads every file as main does. The parser never removes a finding, so a
# login form that only the syntax tree could read is still flagged, and a form main reads stays silent.
EXPO_DEP=',"expo-apple-authentication":"7.2.0"'
INV_DEP=',"@invertase/react-native-apple-authentication":"2.5.1"'
GSI_CAP='export const login = () => GoogleSignIn.signIn();'
gsi_case "gsi-10 a named signInAsync import gets the main answer, flagged" "$EXPO_DEP" "import { signInAsync } from \"expo-apple-authentication\";
$GSI_CAP
export const apple = () => signInAsync();" 1
gsi_case "gsi-11 a namespace import not named AppleAuthentication gets the main answer, flagged" "$EXPO_DEP" "import * as Apple from \"expo-apple-authentication\";
$GSI_CAP
export const apple = () => Apple.signInAsync();" 1
gsi_case "gsi-12 a LOGIN options variable gets the main answer, flagged" "$INV_DEP" "$GSI_CAP
const options = { requestedOperation: appleAuth.Operation.LOGIN };
export const apple = () => appleAuth.performRequest(options);" 1
gsi_case "gsi-13 a parenthesized TypeScript wrapper gets the main answer, flagged" "$INV_DEP" "$GSI_CAP
export const apple = () => appleAuth.performRequest({ requestedOperation: (appleAuth.Operation.LOGIN as any) });" 1
gsi_case "gsi-14 a LOGIN value followed by as any is read by main and stays silent" "$INV_DEP" "$GSI_CAP
export const apple = () => appleAuth.performRequest({ requestedOperation: appleAuth.Operation.LOGIN as any });" 0
gsi_case "gsi-15 a qualified AppleAuthentication.signInAsync call is read by main and stays silent" "$EXPO_DEP" "import * as AppleAuthentication from \"expo-apple-authentication\";
const providers = { AppleAuthentication };
$GSI_CAP
export const apple = () => providers.AppleAuthentication.signInAsync();" 0
# These need @babel/parser, which CI installs globally. A GoogleSignin call counts only as a CallExpression
# the parser found, so without a parser, or in a file it cannot read, the lower-case form adds nothing.
gsi_parser="${BABEL_PARSER_DIR:-}"
[ -f "$gsi_parser/package.json" ] || gsi_parser="$(npm root -g 2>/dev/null)/@babel/parser"
if command -v node >/dev/null 2>&1 && [ -f "$gsi_parser/package.json" ]; then
  gsi_case "gsi-1 a Google-only React Native app using GoogleSignin is flagged" '' 'import { GoogleSignin } from "@react-native-google-signin/google-signin";
export const login = () => GoogleSignin.signIn();' 1
  gsi_case "gsi-8 GoogleSignin.signInSilently() is flagged" '' 'export const restore = () => GoogleSignin.signInSilently();' 1
  gsi_case "gsi-9 GoogleSignin.hasPlayServices() is flagged" '' 'export const ready = () => GoogleSignin.hasPlayServices();' 1
  gsi_case "gsi-23 a file the parser cannot read adds no lower-case trigger" '' 'import data from "./data.json" assert { type: "json" };
export const pattern = /GoogleSignin.signIn()/;' 0
  gsi_case "gsi-19 a GoogleSignin call inside a regex literal stays silent" '' 'export const pattern = /GoogleSignin.signIn()/;' 0
  gsi_case "gsi-20 a GoogleSignin call as text in a nested template stays silent" '' 'export const help = `Example: ${`GoogleSignin.signIn()`}`;' 0
  gsi_case "gsi-21 a GoogleSignin call written as JSX text stays silent" '' 'export const H = () => <Text>GoogleSignin.signIn()</Text>;' 0 Help.tsx
  gsi_case "gsi-22 a real GoogleSignin call inside a template interpolation is flagged" '' 'export const go = () => `${GoogleSignin.signIn()}`;' 1
else
  printf 'SKIP  gsi-1, gsi-8, gsi-9, gsi-19 to gsi-23 need node and @babel/parser\n'
fi

D="$(gs_ios H.swift 'let s = HKHealthStore()
let c = CKContainer.default()')"
gs_check "health-1 HealthKit plus CloudKit is flagged" "$D" 'APPLE-5.1.3-HEALTH-DATA-ICLOUD' 1
D="$(gs_ios H.swift 'let s = HKHealthStore()')"
gs_check "health-2 HealthKit alone stays silent" "$D" 'APPLE-5.1.3-HEALTH-DATA-ICLOUD' 0
# Schedule 2 section 3.8(b). An auto-renewable subscription needs Terms of Use and Privacy Policy links in the app.
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod')"
gs_check "subt-1 a subscription with no Terms of Use link is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
Link("Terms of Use", destination: URL(string: "https://realbackend.io/terms")!)')"
gs_check "subt-2 a Terms of Use link stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
let link = URL(string: "https://www.apple.com/legal/internet-services/itunes/dev/stdeula/")')"
gs_check "subt-3 the Apple standard EULA link stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(gs_ios Store.swift 'let result = try await coins.purchase()')"
gs_check "subt-4 a one-time purchase with no subscription stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
SubscriptionStoreView(groupID: "premium").storeButton(.hidden, for: .policies)')"
gs_check "subt-5 SubscriptionStoreView with hidden policies is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
Link("Terms", destination: URL(string: "https://realbackend.io/terms")!)')"
gs_check "subt-6 a link labelled Terms stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
SubscriptionStoreView(groupID: "premium").storeButton(.visible, for: .policies)')"
gs_check "subt-7 a paywall with SubscriptionStoreView stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
Link("利用規約", destination: URL(string: "https://realbackend.io/legal")!)')"
gs_check "subt-8 a translated terms link stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
let searchTerms = query.split(separator: " ")')"
gs_check "subt-9 a searchTerms variable is not a terms link" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
guard ok else { throw StoreError.illegalState }')"
gs_check "subt-10 illegalState is not a legal link" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
let preconditions = [ready]')"
gs_check "subt-11 preconditions is not a conditions link" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
let color = UIColor(named: "AGBlue")')"
gs_check "subt-12 AGBlue is not an AGB link" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
Button("Legal") { showLegal = true }')"
gs_check "subt-13 a Legal button stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
Link("AGB", destination: URL(string: "https://realbackend.io/agb")!)')"
gs_check "subt-14 an AGB link stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod')"
rr_run "$D"; rm -rf "$D"
rr_has 'MEDIUM.*APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' && ok "subt-15 the finding is medium severity" || bad "subt-15 the finding is medium severity"
# Identifiers, comments and license headers are not a terms link, even when they hold a counter word.
n=15
for c in 'let isLegal = true' 'let legalAge = 18' 'let weatherConditions = [today]' '// handle edge conditions here' 'var termsAccepted = false' 'struct TermsOfSale {}' '// Licensed under the terms of the MIT license' '/* Terms of Use go here */' '// SubscriptionStoreView later'; do
  n=$((n+1)); D="$(gs_ios Paywall.swift "let period = product.subscription?.subscriptionPeriod
$c")"
  gs_check "subt-$n not a terms link. $c" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
done
# A terms URL path or a translated terms phrase in a string literal is a link.
for c in 'let u = URL(string: "https://realbackend.io/tos")' 'let u = "https://realbackend.io/user-agreement"' 'let u = "https://realbackend.io/eula"' 'let u = "https://realbackend.fr/cgv"' 'Text("使用条款")' 'Text("Kullanım Koşulları")' 'Text("Gebruiksvoorwaarden")' "Text(\"Conditions d'utilisation\")" 'Text("CGU")' 'Text("Términos de uso")' 'Text("Termini di utilizzo")' 'Text("Termos de uso")' 'Text("이용약관")'; do
  n=$((n+1)); D="$(gs_ios Paywall.swift "let period = product.subscription?.subscriptionPeriod
$c")"
  gs_check "subt-$n a terms link stays silent. $c" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
done
# A key resolved from a localized strings file counts when the file holds the terms phrase.
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
Text("paywall.footer")')"
printf '{"strings":{"paywall.footer":{"localizations":{"en":{"stringUnit":{"value":"Terms of Use"}}}}}}' > "$D/App/Localizable.xcstrings"
gs_check "subt-38 a terms phrase in Localizable.xcstrings stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
Text("footer")')"
printf '"footer" = "Terms of Use";\n' > "$D/App/Localizable.strings"
gs_check "subt-39 a terms phrase in Localizable.strings stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# Flutter and React Native reach the subscription through a plugin. Dart literals and JSX text count.
subt_flutter() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/Runner" "$d/lib"
  printf 'name: t\ndependencies:\n  in_app_purchase: ^3.2.0\n' > "$d/pubspec.yaml"
  printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$d/ios/Runner/Info.plist"
  printf "const policy = 'https://realbackend.io/privacy-policy';\nfinal p = details.subscriptionPeriod;\n%s\n" "$1" > "$d/lib/paywall.dart"
  echo "$d"
}
subt_rn() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/App" "$d/src"
  printf '{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"}}' > "$d/package.json"
  printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$d/ios/App/Info.plist"
  printf "const policy = 'https://realbackend.io/privacy-policy';\nconst subs = await getSubscriptions({skus});\n%s\n" "$1" > "$d/src/Paywall.tsx"
  echo "$d"
}
gs_check "subt-40 a Flutter subscription with no terms link is flagged" "$(subt_flutter 'final termsAccepted = false;')" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
gs_check "subt-41 a Flutter Text with Terms of Use stays silent" "$(subt_flutter "Text('Terms of Use')")" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
gs_check "subt-42 a React Native subscription with no terms link is flagged" "$(subt_rn 'const termsAccepted = false;')" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
gs_check "subt-43 React Native JSX text Terms of Use stays silent" "$(subt_rn 'return <Text onPress={open}>Terms of Use</Text>;')" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# Text that spans lines is read whole. Prettier JSX, a Swift multi-line literal, a JS template literal.
gs_check "subt-44 multi-line JSX text Terms of Use stays silent" "$(subt_rn 'return (
  <Text onPress={open}>
    Terms of Use
  </Text>
);')" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
let footer = """
    Terms of Use
    """')"
gs_check "subt-45 a Swift multi-line literal with Terms of Use stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
TICK="$(printf '\140')"
gs_check "subt-46 a multi-line JS template literal with Terms of Use stays silent" "$(subt_rn "const label = ${TICK}
  Terms of Use
${TICK};")" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# Nested i18next locale files are strings files.
D="$(subt_rn 'const footer = t("paywall.footer");')"; mkdir -p "$D/public/locales/en"
printf '{"paywall":{"footer":"Terms of Use"}}' > "$D/public/locales/en/translation.json"
gs_check "subt-47 a terms label in public/locales/en/translation.json stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_rn 'const footer = t("legal.link");')"; mkdir -p "$D/locales/de"
printf '{"legal":{"link":"Nutzungsbedingungen"}}' > "$D/locales/de/common.json"
gs_check "subt-48 a terms label in locales/de/common.json stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# Common real labels, as a whole literal, JSX text with an escaped ampersand, or a WebView URL.
n=48
for c in 'let l = "Terms and Privacy"' 'let l = "Terms & Privacy"' 'let l = "Terms · Privacy"' 'let l = "Subscription Terms"' 'let l = "Usage Terms"' 'let l = "License Agreement"' 'let l = "Legal Info"' 'let l = "Legal Notice"' 'let l = "ToS"' 'WebView(url: URL(string: "https://realbackend.io/legal")!)'; do
  n=$((n+1)); D="$(gs_ios Paywall.swift "let period = product.subscription?.subscriptionPeriod
$c")"
  gs_check "subt-$n a terms label stays silent. $c" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
done
gs_check "subt-59 JSX Terms {&} Conditions stays silent" "$(subt_rn 'return <Text onPress={open}>Terms {"&"} Conditions</Text>;')" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# The trigger is code. A comment or a string that names the API is not a subscription.
D="$(gs_ios Paywall.swift '// TODO subscriptionPeriod')"
gs_check "subt-60 a subscriptionPeriod comment is not a subscription" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(gs_ios Paywall.swift 'let note = "we never use .autoRenewable"')"
gs_check "subt-61 a .autoRenewable string is not a subscription" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# A terms phrase inside a log, analytics or search string is not a link.
n=61
for c in 'print("Terms of Service loaded")' 'Analytics.log("terms of use viewed")' 'let q = "terms of service search"' 'let u = "https://realbackend.io/terms-of-sale"' 'let img = "https://realbackend.io/img/terms.png"' 'let f = "https://realbackend.io/fonts/eula.woff2"'; do
  n=$((n+1)); D="$(gs_ios Paywall.swift "let period = product.subscription?.subscriptionPeriod
$c")"
  gs_check "subt-$n not a terms link. $c" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
done
# A strings value counts when it holds a full terms phrase, or its key names the terms.
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
Text("footer")')"
printf '"footer" = "By subscribing you accept the terms and the renewal rules shown here";\n' > "$D/App/Localizable.strings"
gs_check "subt-68 a long strings value with only a bare terms word is not a link" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
Text("terms_link")')"
printf '"terms_link" = "Read the legal details before you subscribe to the premium plan";\n' > "$D/App/Localizable.strings"
gs_check "subt-69 a strings value under a terms key stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# A bare Terms or Legal word inside a UI label, a terms path segment, a markdown link, or a phrase shown in the UI counts.
n=69
for c in 'Link("View Terms", destination: URL(string: "https://realbackend.io/x")!)' 'Text("Read our Terms")' 'let u = "https://realbackend.io/legal-terms"' 'let u = "/subscription-terms"' 'let u = "https://realbackend.io/policies/terms-of-use-2024"' 'let u = "https://realbackend.io/docs/terms.pdf"' 'let u = "https://realbackend.io/tou"' 'let md = "You agree to our [Terms of Use](https://realbackend.io/x) today"' 'let footer = "By subscribing you agree to our Terms of Use"
Text(footer)' 'label.text = "By subscribing you agree to our Terms of Use"' 'let t = "Read the Terms of Service"
button.title = t'; do
  n=$((n+1)); D="$(gs_ios Paywall.swift "let period = product.subscription?.subscriptionPeriod
$c")"
  gs_check "subt-$n a terms link stays silent. $c" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
done
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
Text("paywall.footer")')"
printf '"paywall.footer" = "By subscribing you agree to our Terms of Use and Privacy Policy";\n' > "$D/App/Localizable.strings"
gs_check "subt-81 a strings sentence with a terms phrase under any key stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
gs_check "subt-82 JSX text View Terms stays silent" "$(subt_rn 'return <Text onPress={open}>View Terms</Text>;')" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# A phrase only logged, a lowercase search word, and a tours path are still not a terms link.
n=82
for c in 'let m = "Terms of Use opened"
print(m)' 'Text("Your search terms returned nothing")' 'let u = "https://realbackend.io/tours"'; do
  n=$((n+1)); D="$(gs_ios Paywall.swift "let period = product.subscription?.subscriptionPeriod
$c")"
  gs_check "subt-$n not a terms link. $c" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
done
# Best-effort, leaning silent. A T and C label, a short lowercase terms label, a localized terms word,
# a terms host and a terms-named identifier passed to a UI or link call all count (round 5).
n=85
for c in 'Text("T&C")' 'Text("T&Cs")' 'Text("T & C")' 'Button("view terms") { }' 'Text("read our terms")' 'Text("see legal")' 'label.text = "view terms"' 'Text("Regulamin")' 'Text("Warunki")' 'Text("Användarvillkor")' 'Text("Villkor")' 'Text("Ketentuan")' 'Text("Syarat")' 'Text("Conditions")' 'Text("Términos")' 'Text("Condiciones")' 'Text("Termini")' 'Text("Condizioni")' 'Text("Voorwaarden")' 'Text("条款")' 'Text("شروط")' 'Text("Условия")' 'let u = "https://terms.x.io/"' 'Link("Read", destination: Constants.termsURL)' 'openURL(termsURL)' 'Text(Strings.termsOfUse)' 'UIApplication.shared.open(Config.eulaURL)'; do
  n=$((n+1)); D="$(gs_ios Paywall.swift "let period = product.subscription?.subscriptionPeriod
$c")"
  gs_check "subt-$n a terms link stays silent. $c" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
done
D="$(gs_ios Paywall.swift 'let period = product.subscription?.subscriptionPeriod
Text("footer")')"
printf '"footer" = "Regulamin";\n' > "$D/App/Localizable.strings"
gs_check "subt-113 a localized terms word in Localizable.strings stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
gs_check "subt-114 lowercase JSX text read our terms stays silent" "$(subt_rn 'return <Text onPress={open}>read our terms</Text>;')" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# A log call and a non-terms identifier are still flagged.
n=114
for c in 'Analytics.log("view terms")' 'Button(action: { termsAccepted = true }) { }'; do
  n=$((n+1)); D="$(gs_ios Paywall.swift "let period = product.subscription?.subscriptionPeriod
$c")"
  gs_check "subt-$n not a terms link. $c" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
done
# A RevenueCatUI paywall shows the terms links set in the RevenueCat dashboard, like SubscriptionStoreView.
D="$(gs_ios Paywall.swift 'import RevenueCatUI
let period = product.subscriptionPeriod
PaywallView(displayCloseButton: true)')"
gs_check "subt-117 a RevenueCatUI PaywallView stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(gs_ios Paywall.swift 'import RevenueCatUI
let period = product.subscriptionPeriod
var body: some View { Home().presentPaywallIfNeeded(requiredEntitlementIdentifier: "pro") }')"
gs_check "subt-118 a RevenueCatUI presentPaywallIfNeeded stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
gs_check "subt-119 a React Native RevenueCatUI paywall stays silent" "$(subt_rn 'import RevenueCatUI from "react-native-purchases-ui";
await RevenueCatUI.presentPaywall();')" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
gs_check "subt-120 a Flutter RevenueCatUI paywall stays silent" "$(subt_flutter "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';
await RevenueCatUI.presentPaywall();")" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(gs_ios Paywall.swift 'import RevenueCat
let period = product.subscriptionPeriod
let result = try await Purchases.shared.purchase(package: pkg)')"
gs_check "subt-121 RevenueCat used for purchases only is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(gs_ios Paywall.swift 'let period = product.subscriptionPeriod
PaywallView(displayCloseButton: true)')"
gs_check "subt-122 an own PaywallView without RevenueCatUI is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# The RevenueCatUI import and the paywall must share a file. An @_exported import covers the whole module.
D="$(gs_ios Store.swift 'import RevenueCatUI
let ready = true')"
printf '%s\n' 'let period = product.subscriptionPeriod' 'struct PaywallView: View { var body: some View { Text("Upgrade") } }' > "$D/App/Paywall.swift"
gs_check "subt-123 an own PaywallView in a file without the RevenueCatUI import is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(gs_ios Exports.swift '@_exported import RevenueCatUI')"
printf '%s\n' 'let period = product.subscriptionPeriod' 'PaywallView(displayCloseButton: true)' > "$D/App/Paywall.swift"
gs_check "subt-124 an @_exported RevenueCatUI import covers a PaywallView in another file" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
subt_cap() {
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/App/App" "$d/src"
  printf '{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}' > "$d/package.json"
  printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$d/ios/App/App/Info.plist"
  printf "const policy = 'https://realbackend.io/privacy-policy';\nconst subs = await getSubscriptions({skus});\n%s\n" "$1" > "$d/src/paywall.ts"
  echo "$d"
}
gs_check "subt-125 a Capacitor RevenueCatUI presentPaywall stays silent" "$(subt_cap "import { RevenueCatUI } from '@revenuecat/purchases-capacitor-ui';
await RevenueCatUI.presentPaywall();")" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
gs_check "subt-125b a Capacitor subscription with no paywall is flagged" "$(subt_cap 'const termsAccepted = false;')" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(gs_ios Paywall.m '@import RevenueCatUI;
RCPaywallViewController *vc = [[RCPaywallViewController alloc] initWithOffering:nil displayCloseButton:YES shouldBlockTouchEvents:NO dismissRequestedHandler:nil];')"
printf '%s\n' 'let period = product.subscriptionPeriod' > "$D/App/Store.swift"
gs_check "subt-126 an Objective-C RCPaywallViewController stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
gs_clear() {  # $1 label, $2 dir, $3 id. Absent, and the scan ran to the end.
  rr_run "$2"
  ! rr_has "$3" && rr_has '^Scan time\. ' && ok "gs $1" || bad "gs $1 (rc=$RC)"
  rm -rf "$2"
}
# issue #2434. A barrel re-export one level away, or a Dart part file, shares the RevenueCatUI import.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/iap.ts"
gs_clear "subt-127 a Capacitor paywall behind a one-level barrel re-export stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "export { RevenueCatUI } from '@revenuecat/purchases-capacitor';\n" > "$D/src/iap.ts"; printf "import '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/gate.ts"
gs_check "subt-128 a RevenueCatUI re-exported from the purchases package, not the UI package, is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "export * from './ui';\n" > "$D/src/iap.ts"
printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/ui.ts"
gs_check "subt-129 a two-level barrel chain is still flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
await RevenueCatUI.presentPaywall();")"
printf "import 'package:flutter/material.dart';\nimport 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\nvoid main() => runApp(const App());\n" > "$D/lib/main.dart"
gs_clear "subt-130 a paywall in a Dart part file shares its library's RevenueCat import" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_flutter "part of app_lib;
await RevenueCatUI.presentPaywall();")"
printf "library app_lib;\nimport 'package:flutter/material.dart';\nimport 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\nvoid main() => runApp(const App());\n" > "$D/lib/main.dart"
gs_clear "subt-131 a Dart part file named by its library's part directive stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_flutter "part of 'unrelated.dart';
await RevenueCatUI.presentPaywall();")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'other.dart';\n" > "$D/lib/main.dart"
printf "part of 'main.dart';\n" > "$D/lib/other.dart"
printf "part of 'unrelated.dart';\n" > "$D/lib/unrelated.dart"
gs_check "subt-132 a Dart part file whose own library has no RevenueCat import is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'missing.dart';
await RevenueCatUI.presentPaywall();")"
mv "$D/lib/paywall.dart" "$D/lib/a.dart"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'data.dart';\n" > "$D/lib/main.dart"
printf "part of 'main.dart';\n" > "$D/lib/data.dart"
gs_check "subt-133 a part directive for data.dart does not cover a file named a.dart" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { helper } from './helpers';
export const PaywallView = () => helper;")"
printf "import { CustomerCenter } from '@revenuecat/purchases-capacitor-ui';\nexport const helper = 1;\n" > "$D/src/helpers.ts"
gs_check "subt-134 a helper that imports the UI package without re-exporting it is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
  printf "export {\n  RevenueCatUI,\n} from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/iap.ts"
gs_clear "subt-135 a multi-line named re-export of RevenueCatUI used through that name stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_flutter "part of 'b.dart';
await RevenueCatUI.presentPaywall();")"
mkdir -p "$D/lib/a"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n" > "$D/lib/a/a.dart"
printf "part 'paywall.dart';\n" > "$D/lib/b.dart"
gs_check "subt-136 a part directive in another folder does not cover a same-named file" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'app_lib';
await RevenueCatUI.presentPaywall();")"
{ printf "library app_lib;\nimport 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n"
  i=0; while [ "$i" -lt 6000 ]; do printf 'final v%s = "padding padding padding padding";\n' "$i"; i=$((i+1)); done; } > "$D/lib/main.dart"
gs_clear "subt-137 a large library file with the part directive still covers its part" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { helper } from './iap';
export const PaywallView = () => helper;")"
  printf "export * from '@revenuecat/purchases-capacitor-ui';\nexport const helper = 1;\n" > "$D/src/iap.ts"
gs_check "subt-138 importing only an unrelated helper from a re-exporting barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
  printf "const example = \`export * from '@revenuecat/purchases-capacitor-ui'\`;\nexport const RevenueCatUI = { show: () => example };\n" > "$D/src/iap.ts"
gs_check "subt-139 re-export text inside a template string is not a re-export" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
  printf "export const RevenueCatUI = { presentPaywall: () => 1 };\n" > "$D/src/iap.ts"
  mkdir -p "$D/src/iap"; printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/iap/index.ts"
gs_check "subt-140 the file module resolution picks wins over a folder index that re-exports" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import * as iap from './iap';
await iap.RevenueCatUI.presentPaywall();")"
  printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/iap.ts"
gs_clear "subt-141 a namespace import that calls a paywall member through a re-exporting barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
  printf "export * from '@revenuecat/purchases-capacitor-ui';\nexport const RevenueCatUI = {};\n" > "$D/src/iap.ts"
gs_check "subt-142 a name the barrel declares itself shadows its star re-export" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "const { RevenueCatUI } = require('./iap');
await RevenueCatUI.presentPaywall();")"
  printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/iap.ts"
gs_clear "subt-143 a require of a re-exporting barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(mktemp -d)"
  for rc_app in one two; do
    mkdir -p "$D/$rc_app/ios/Runner" "$D/$rc_app/lib"
    printf 'name: %s\ndependencies:\n  in_app_purchase: ^3.2.0\n' "$rc_app" > "$D/$rc_app/pubspec.yaml"
    printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/$rc_app/ios/Runner/Info.plist"
    printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n" > "$D/$rc_app/lib/main.dart"
    printf "part of 'main.dart';\nconst policy = 'https://realbackend.io/privacy-policy';\nfinal p = details.subscriptionPeriod;\nawait RevenueCatUI.presentPaywall();\n" > "$D/$rc_app/lib/paywall.dart"
  done
gs_clear "subt-144 two Flutter apps scanned in one run each see their own library import" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { presentPaywall } from './iap';
await presentPaywall();")"
printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/iap.ts"
gs_check "subt-145 a bare presentPaywall is not a Capacitor export, so it is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "export * from '@revenuecat/purchases-capacitor-ui';\nconst Local = {};\nexport { Local as RevenueCatUI };\n" > "$D/src/iap.ts"
gs_check "subt-146 a local value re-exported under the RevenueCat name shadows the star re-export" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
const presentPaywall = 1;
RevenueCatUI.configure(presentPaywall);")"
printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/iap.ts"
gs_check "subt-147 an imported RevenueCatUI that is never called is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "const t = \`a \\\\\` export * from '@revenuecat/purchases-capacitor-ui'\`;\nexport const RevenueCatUI = {};\n" > "$D/src/iap.ts"
gs_check "subt-148 re-export text after an escaped backtick is not a re-export" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
await RevenueCatUI.presentPaywall();")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart' as rc;\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-149 a prefixed Dart import does not cover an unprefixed call" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
await rc.RevenueCatUI.presentPaywall();")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart' as rc;\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_clear "subt-150 a prefixed Dart import covers a prefixed call" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_flutter "part of 'main.dart';
class PaywallView {}
PaywallView();")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-151 a class the part file declares itself shadows the RevenueCat widget" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
await RevenueCatUI.presentPaywall();")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\nfinal s = '''\npart 'paywall.dart';\n''';\n" > "$D/lib/main.dart"
gs_check "subt-152 a part directive inside a Dart string does not make a part" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
CAPUI="export * from '@revenuecat/purchases-capacitor-ui';"
D="$(subt_cap "import { RevenueCatUI } from './iap';
export const Upgrade = () => <IonText>Don't miss Pro</IonText>;
export const open = () => RevenueCatUI.presentPaywall();")"
mv "$D/src/paywall.ts" "$D/src/paywall.tsx"; printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_clear "subt-153 an apostrophe in JSX text does not hide a later paywall call" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
export const B = () => <IonButton><IonText>Pro</IonText><IonIcon onClick={() => RevenueCatUI.presentPaywall()} /></IonButton>;")"
mv "$D/src/paywall.ts" "$D/src/paywall.tsx"; printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_clear "subt-154 a JSX closing tag does not hide a paywall call on the same line" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
export function open(RevenueCatUI) { return RevenueCatUI.presentPaywall(); }")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-155 a parameter named like the import shadows it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
export function open() { const RevenueCatUI = mock; return RevenueCatUI.presentPaywall(); }")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-156 a local named like the import shadows it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "%s\nconst Local = {};\nexport const helper = 1, RevenueCatUI = Local;\n" "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-157 a later declarator in an exported const shadows the star re-export" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
PaywallView();")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\npart 'models.dart';\n" > "$D/lib/main.dart"
printf "part of 'main.dart';\nclass PaywallView {}\n" > "$D/lib/models.dart"
gs_check "subt-158 a class a sibling part declares shadows the RevenueCat widget" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
if (typeof RevenueCatUI.presentPaywall === 'function') { ready = true; }")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-159 a paywall member that is only referenced, not called, is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
if (ready) /RevenueCatUI.presentPaywall()/g.test(value);")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-160 a regex after an if condition is not code" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import RCUI from './iap';
export const P = () => <RCUI.Paywall />;")"
printf "export { default } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
gs_clear "subt-161 an aliased default import rendered as JSX through a barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "export const helper = base\n/*\n%s\n*/\n" "$CAPUI" > "$D/src/iap.ts"; printf "import '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/gate.ts"
gs_check "subt-162 a re-export inside a barrel comment is not a re-export" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
RevenueCatUI.presentPaywall();")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\nclass RevenueCatUI {}\n" > "$D/lib/main.dart"
gs_check "subt-163 a class the library declares shadows RevenueCatUI in its part" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "export * from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
gs_check "subt-164 a star re-export of the RN package does not carry its default RevenueCatUI" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "export { default as RevenueCatUI } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
gs_clear "subt-165 the RN default re-exported under a name stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_flutter "part of 'main.dart';
RevenueCatUI.presentPaywall();")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart' hide RevenueCatUI;\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-166 a name the Dart import hides does not count" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
PaywallView();")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart' show RevenueCatUI;\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-167 a widget the Dart import does not show does not count" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
final presentPaywall = 1;
RevenueCatUI.configure(presentPaywall);")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-168 a Dart RevenueCatUI member that shows no paywall does not count" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import type { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-169 a type-only import does not count" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { type RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-170 an inline type import does not count" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import * as iap from './iap';
await iap.RevenueCatUI.presentPaywall();")"
printf "export const helper = 1;\n" > "$D/src/iap.ts"; printf "import '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/gate.ts"
gs_check "subt-171 a namespace import of a barrel that re-exports nothing is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
const s = \`RevenueCatUI.presentPaywall()\`;")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-172 a paywall call inside template text is not code" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
const r = /RevenueCatUI.presentPaywall()/;")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-173 a paywall call inside a regex literal is not code" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
RevenueCatUI.presentPaywall();")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\nfinal RevenueCatUI = Mock();\n" > "$D/lib/main.dart"
gs_check "subt-174 a Dart top-level variable named RevenueCatUI shadows the import" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
const Type paywallType = PaywallView;")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-175 a Dart widget named but never constructed does not count" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
export const Help = () =>
  <p>RevenueCatUI.presentPaywall()</p>;")"
mv "$D/src/paywall.ts" "$D/src/paywall.tsx"; printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-176 a paywall call written as JSX text is not code" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
export function open() {
  const { RevenueCatUI } = require('./mock');
  RevenueCatUI.presentPaywall();
}")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"; printf "export const RevenueCatUI = { presentPaywall() {} };\n" > "$D/src/mock.ts"
gs_check "subt-177 a local require of the same name shadows the import" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
void open() { RevenueCatUI.presentPaywall(); }")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\nimport 'mock.dart';\npart 'paywall.dart';\nfinal Mock RevenueCatUI = Mock();\n" > "$D/lib/main.dart"
gs_check "subt-178 a typed Dart variable named RevenueCatUI shadows the import" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "export const RevenueCatUI = { presentPaywall() {} };\n" > "$D/src/iap.ts"; printf '%s\n' "$CAPUI" > "$D/src/iap.ios.ts"
gs_check "subt-179 a Capacitor app reads the plain barrel, not the .ios one" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "export const RevenueCatUI = {};\n" > "$D/src/iap.ts"; printf "export { default as RevenueCatUI } from 'react-native-purchases-ui';\n" > "$D/src/iap.ios.ts"
gs_clear "subt-180 a React Native app reads the .ios barrel first" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "%s\nexport const sdkConfig = {\n  RevenueCatUI: { enabled: true }\n};\n" "$CAPUI" > "$D/src/iap.ts"
gs_clear "subt-181 a property key in an exported initializer does not shadow the star re-export" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_rn "import RCUI from './iap';
export const P = () => <RCUI.OriginalTemplatePaywallFooterContainerView />;")"
printf "export { default } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
gs_clear "subt-182 an original-template paywall footer through a barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_rn "import RCUI from './iap';
export const P = () => <RCUI.PaywallFooterContainerView />;")"
printf "export { default } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
gs_clear "subt-183 a paywall footer through a barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywallIfNeeded({ requiredEntitlementIdentifier: 'pro' });")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_clear "subt-184 presentPaywallIfNeeded through a barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "%s\nexport const { RevenueCatUI } = local;\n" "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-185 a destructured export shadows the star re-export" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
export const open = <T,>(RevenueCatUI: T) => { RevenueCatUI.presentPaywall(); };")"
mv "$D/src/paywall.ts" "$D/src/paywall.tsx"; printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-186 a generic arrow in a tsx file is not JSX, so its parameter still shadows" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import RCUI from './iap';
export const P = () => <RCUI.Paywall />;")"
printf "export { default } from 'react-native-purchases-ui';\n" > "$D/src/iap.native.ts"
gs_clear "subt-187 a React Native .native barrel is read" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
const prefix = 'prefix}';
const text = \`\${prefix.replace('}', '') + \`}\`} R.presentPaywall() \`;")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-188 a nested template inside an interpolation stays text" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
export const open = <T = any>(R: any) => { R.presentPaywall(); };")"
mv "$D/src/paywall.ts" "$D/src/paywall.tsx"; printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-189 a generic with a default in a tsx file is not JSX, so its parameter shadows" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
export const open = <T = any>(arg: T) => R.presentPaywall();")"
mv "$D/src/paywall.ts" "$D/src/paywall.tsx"; printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_clear "subt-190 a real paywall call after a generic arrow in a tsx file stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
export const open = <const T>(R: T) => { R.presentPaywall(); };")"
mv "$D/src/paywall.ts" "$D/src/paywall.tsx"; printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-191 a const generic in a tsx file is not JSX, so its parameter shadows" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
export async function inspect(lines) {
  for await (const line of lines)
    /R.presentPaywall()/.test(line);
}")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-192 a regex after a for await condition is not code" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
class Mock { void presentPaywall() {} }
void open({required Mock RevenueCatUI}) { RevenueCatUI.presentPaywall(); }")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-193 a Dart named parameter called RevenueCatUI shadows the import" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
class PreviewUi { Object PaywallView() => Object(); }
void open() { final ui = PreviewUi(); ui.PaywallView(); }")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart' as ui;\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-194 a Dart local named like the import prefix shadows it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
const prefix = 'prefix}';
const text = \`\${prefix.replace('}', '') + \`R.presentPaywall()\`}\`;")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-195 a quoted brace inside an interpolation does not end it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
const help = \`\${value.replace(/[}\`]/g, '')} R.presentPaywall() \`;")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-196 a file the lexer cannot read cleanly gives no clearance" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import { R } from './iap';
const help = <div title=\"C:\\\" >\" R.presentPaywall() </div>;")"
printf "export { default as R } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
gs_check "subt-197 a JSX attribute string takes no backslash escape" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
R.presentPaywall();")"
printf "import { customPaywall as UI } from './custom';\nexport { UI as RevenueCatUI };\nexport function loadSdk() {\n  const { RevenueCatUI: UI } =\n    require('@revenuecat/purchases-capacitor-ui');\n  return UI;\n}\n" > "$D/src/iap.ts"
printf "export const customPaywall = { presentPaywall() {} };\n" > "$D/src/custom.ts"
gs_check "subt-198 a re-exported name bound twice in the barrel does not count" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import R from './iap';
R.presentPaywall();")"
printf "import UI from 'react-native-purchases-ui';\nimport CustomUI from './custom';\nexport default UI\n  && CustomUI;\n" > "$D/src/iap.ts"
printf "export default { presentPaywall() {} };\n" > "$D/src/custom.ts"
gs_check "subt-199 a default export that continues on the next line does not count" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
class PreviewUi { Object PaywallView() => Object(); }
void open(List<PreviewUi> previews) { for (final ui in previews) { ui.PaywallView(); } }")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart' as ui;\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-200 a Dart for-in variable named like the prefix shadows it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
class PreviewUi { Object PaywallView() => Object(); }
void open() { final PreviewUi other = PreviewUi(), ui = PreviewUi(); ui.PaywallView(); }")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart' as ui;\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-201 a later Dart declarator named like the prefix shadows it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import { RevenueCatUI } from './iap';
RevenueCatUI.presentPaywall();")"
printf "export { default as RevenueCatUI } from 'react-native-purchases-ui';\n" > "$D/src/iap.ios.ts"; printf "export const RevenueCatUI = { presentPaywall() {} };\n" > "$D/src/iap.js"
gs_check "subt-202 React Native barrels in two extensions must agree" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
R.presentPaywall();")"
printf "import { settings } from './settings';\n%s\nexport const { RevenueCatUI: options } = settings;\n" "$CAPUI" > "$D/src/iap.ts"
gs_clear "subt-203 a destructuring key in an export is not a declared name" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RC } from './iap';
RC.presentPaywall();")"
printf "import { RevenueCatUI } from '@revenuecat/purchases-capacitor-ui';\nexport { RevenueCatUI as RC };\n" > "$D/src/iap.ts"
gs_clear "subt-204 a local re-export of the imported RevenueCatUI stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "export const helper = 1; // ; %s\n" "$CAPUI" > "$D/src/iap.ts"; printf "import '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/gate.ts"
gs_check "subt-205 a re-export inside a barrel line comment is not a re-export" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
R.presentPaywall();
const help = \`\${value.replace(/[}\`]/g, '')}\`;")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_clear "subt-206 a real call beside a regex with a brace in an interpolation clears" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "let { RevenueCatUI: UI } = require('@revenuecat/purchases-capacitor-ui');\nUI = mock;\nexport { UI as RevenueCatUI };\n" > "$D/src/iap.ts"
gs_check "subt-207 a barrel binding reassigned before its re-export does not count" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
for (const value of values) {
  if (!value) continue
  /R.presentPaywall()/.test(value);
}")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-208 a regex after continue is not a call" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
Widget PaywallView() => const Placeholder();
Widget build() => PaywallView();")"
printf "import 'package:flutter/material.dart';\nimport 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-209 a Dart function named like the widget shadows it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
Widget get PaywallView => const Placeholder();
Widget build() => PaywallView();")"
printf "import 'package:flutter/material.dart';\nimport 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-210 a Dart getter named like the widget shadows it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
R.presentPaywall();")"
printf "export namespace CustomUI {\n  export function presentPaywall() {}\n}\n" > "$D/src/custom.ts"
printf "%s\nimport * as Preview from './custom';\nexport import RevenueCatUI = Preview.CustomUI;\n" "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-211 an export import alias shadows the star export" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
final text = '\${ /* } */ 'RevenueCatUI.presentPaywall()' }';")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-212 a Dart interpolation comment does not end the interpolation" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import { R } from './iap';
const P = () => <View<Props> />;
R.presentPaywall();")"
printf "export { default as R } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
gs_clear "subt-213 a generic JSX tag still lets a real paywall clear" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_flutter "part of 'main.dart';
Widget footer() => OriginalTemplatePaywallFooterView(contentCreator: (p) => Text(''));")"
printf "import 'package:flutter/material.dart';\nimport 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_clear "subt-214 a Dart original template footer in a part counts" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
R.presentPaywall();
})(function () {")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-215 a closing bracket with no opener makes the file unreadable" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
Widget build() => PaywallView();
final broken = (;")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-216 a Dart part the parser cannot read gives no clearance" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
void open(Object Function() PaywallView) {
  PaywallView();
}")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-217 a Dart function-type parameter shadows the widget" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
void open() => RevenueCatUI.presentPaywall();")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart'\n    if (dart.library.io) 'custom.dart';\npart 'paywall.dart';\n" > "$D/lib/main.dart"
printf "class RevenueCatUI {\n  static void presentPaywall() {}\n}\n" > "$D/lib/custom.dart"
gs_check "subt-218 a conditional Dart import does not count" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
Object build() => PaywallView();")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\npart 'views.g.dart';\n" > "$D/lib/main.dart"
python3 -c "import sys; open(sys.argv[1],'w').write(\"part of 'main.dart';\n/*\" + 'x' * 2000001 + \"*/\nclass PaywallView {}\n\")" "$D/lib/views.g.dart"
gs_check "subt-219 a Dart part too large to read leaves its shadows unknown" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
const text = \`\${ /* } */ \`R.presentPaywall()\` }\`;")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-220 a comment inside a template interpolation does not end it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import { R } from './iap';
const before = 'Home' < R.Paywall.name;")"
printf "export { default as R } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
gs_check "subt-221 a comparison before a paywall member is not JSX" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import { R } from './iap';
R.presentPaywall = async () => {};
await R.presentPaywall();")"
printf "export { default as R } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
gs_check "subt-222 a replaced paywall member does not count" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
let completed = 0;
const total = 10;
const progress = completed++ / total;
export async function show() {
  await R.presentPaywall();
}")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_clear "subt-223 a division after a postfix increment still lets a real paywall clear" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_rn "export const keep = 1;")"
printf "export { default as R } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
printf "import { R } from './iap';\nexport const Screen = () => <R.Paywall />;\n" > "$D/src/Screen.jsx"
gs_clear "subt-224 a .jsx file rendering the paywall counts" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
DLIB="import 'package:flutter/material.dart';\nimport 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n"
D="$(subt_flutter "part of 'main.dart';
PaywallView() => const SizedBox();
Widget buildUpgrade() => PaywallView();")"
printf '%b' "$DLIB" > "$D/lib/main.dart"
gs_check "subt-225 an untyped Dart function named like the widget shadows it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
class FakeUI { Future<void> presentPaywall() async {} }
Future<void> showUpgrade() async {
  final (RevenueCatUI, count) = (FakeUI(), 1);
  await RevenueCatUI.presentPaywall();
}")"
printf '%b' "$DLIB" > "$D/lib/main.dart"
gs_check "subt-226 a Dart record pattern variable shadows RevenueCatUI" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
void g(RevenueCatUI) async { await RevenueCatUI.presentPaywall(); }")"
printf '%b' "$DLIB" > "$D/lib/main.dart"
gs_check "subt-227 an untyped Dart parameter shadows RevenueCatUI" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
final open = (ui) => ui.PaywallView();")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart' as ui;\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-228 a Dart closure parameter named like the prefix shadows it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
void open() { try { run(); } catch (PaywallView) { PaywallView(); } }")"
printf '%b' "$DLIB" > "$D/lib/main.dart"
gs_check "subt-229 a Dart catch parameter shadows the widget" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
R.presentPaywall &&= async () => {};
await R.presentPaywall();")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-230 a compound assignment to the paywall member does not count" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
export function open(\\u0052) {
  return R.presentPaywall();
}")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-232 an escaped identifier makes the file unreadable" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import R from './iap';
await R.presentPaywall();")"
printf "import UI from 'react-native-purchases-ui';\nexport default UI\nconsole.log('loaded');\n" > "$D/src/iap.ts"
gs_clear "subt-233 a default export that ends at a new line statement counts" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { R } from './iap';
R.RevenueCatUI.presentPaywall();")"
printf "export * as R from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/iap.ts"
gs_clear "subt-234 a namespace re-export of the package counts" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
export default /R.presentPaywall()/;")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-235 a regex after export default is not a call" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
<!-- R.presentPaywall();")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-236 an HTML-like comment makes the file unreadable" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
[R.presentPaywall] = [async () => {}];
await R.presentPaywall();")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-237 a destructuring assignment to the paywall member does not count" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import R from './iap';
export const Screen = () => <View><R.Paywall /></View>;")"
printf "export { default } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
gs_clear "subt-238 a paywall nested inside other JSX counts" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
const fraction = count! / total;
R.presentPaywall();")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_clear "subt-239 a division after a non-null assertion still lets a real paywall clear" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_flutter "part of 'main.dart';
Future<void> open() async {
  await RevenueCatUI.presentPaywallIfNeeded('pro');
}")"
printf '%b' "$DLIB" > "$D/lib/main.dart"
gs_clear "subt-240 a Dart presentPaywallIfNeeded call in a part counts" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_flutter "part of 'main.dart';
Iterable<Widget> g(PaywallView) sync* { yield PaywallView(); }")"
printf '%b' "$DLIB" > "$D/lib/main.dart"
gs_check "subt-241 a parameter before sync* shadows the widget" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
class Preview {
  final dynamic value;
  Preview(RevenueCatUI)
      : value = RevenueCatUI.presentPaywall();
}")"
printf '%b' "$DLIB" > "$D/lib/main.dart"
gs_check "subt-242 a constructor parameter before an initializer list shadows RevenueCatUI" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "export const keep = 1;")"
printf "export { default as R } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
printf "import { R } from './iap';\nwith (fakes) { R.presentPaywall(); }\n" > "$D/src/legacy.js"
gs_check "subt-243 a with statement makes the file unreadable" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
if(ok)!/RevenueCatUI.presentPaywall()/.test(s);")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-244 a not after a control paren starts a regex" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
const next = list.with(0, 1);
R.presentPaywall();")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_clear "subt-245 a with method call still lets a real paywall clear" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
R.presentPaywall();")"
printf "import { customUI } from './custom';\n%s\nexport const helper = () =>\n  1, RevenueCatUI = customUI;\n" "$CAPUI" > "$D/src/iap.ts"
printf "export const customUI = { presentPaywall: () => {} };\n" > "$D/src/custom.ts"
gs_check "subt-246 a later declarator on the next line shadows the star export" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
Widget preview() {
  Widget PaywallView<T>() => const SizedBox.shrink();
  return PaywallView();
}")"
printf '%b' "$DLIB" > "$D/lib/main.dart"
gs_check "subt-247 a generic Dart function named like the widget shadows it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
const n = 1 / /R.presentPaywall()/.source.length;")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-248 a regex after a division operator is not a call" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import { R } from './iap';
const identity = <T /* data */ extends object>(x: T) => x;
const other = <U
  extends object>(x: U) => x;
R.presentPaywall();")"
printf "export { default as R } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
gs_clear "subt-249 a generic arrow with a comment or newline still lets a real paywall clear" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
const value = count++ /* previous */ / total;
const ratio = count! /* checked */ / total;
R.presentPaywall();")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_clear "subt-250 a comment before a division still lets a real paywall clear" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
const text = \`\${input.replace(/\`/g, '')}\`;
R.presentPaywall();")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_clear "subt-251 a regex inside a template interpolation still lets a real paywall clear" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
export function inspect(values) {
  outer: for (const s of values) {
    if (s) break outer
    /R.presentPaywall()/.test(s);
  }
}")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-252 a regex after a labelled break is not a call" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
while (ok) /R.presentPaywall()/.test(s);")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-253 a regex after a while condition is not a call" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'package:t/main.dart';
Future<void> open() async {
  await RevenueCatUI.presentPaywall();
}")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'package:t/paywall.dart';\n" > "$D/lib/main.dart"
gs_clear "subt-254 a Dart part named by a package URI shares the library import" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_cap "import { RevenueCatUI } from './iap';
const a = \`\${i++ / 2}\`;
const q = j++ / 2; if (z) {
}
const t = \`RevenueCatUI.presentPaywall()\`;
// \`")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-255 a division after a postfix increment in an interpolation is not a regex" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
const a = \`\${i++ / 2}\`; R.presentPaywall(); const b = c / 2;")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_clear "subt-256 a postfix division in an interpolation keeps a real call on the same line" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_cap "import { RevenueCatUI } from './iap';
const t = \`\${count! / total}\`;
const u = \`RevenueCatUI.presentPaywall()\`;
// \`")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-257 an interpolation regex that never closes makes the file unreadable" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
for (;;) { break
  a / '/' + 'RevenueCatUI.presentPaywall()';
  // '
}")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-258 a name after break on the next line is not a label" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
const a = \`\${i ++ / 2}\`;
const q = j++ / 2; if (z) {
}
const t = \`RevenueCatUI.presentPaywall()\`;
// \`")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-259 an interpolation is lexed as code, spaced postfix included" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
const t = \`\${count! / total}\`;
R.presentPaywall();")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_clear "subt-260 a non-null division in an interpolation keeps a real call" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_rn "import { UI } from './iap';
function open() {
  const { ...UI } = { presentPaywall() {} };
  UI.presentPaywall();
}")"
printf "export { default as UI } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
gs_check "subt-261 an object rest declaration shadows the binding" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "export const keep = 1;")"
printf "%s\nexport module RevenueCatUI {\n  export const Paywall = () => null;\n}\n" "$CAPUI" > "$D/src/ui.tsx"
printf "import { RevenueCatUI as R } from './ui';\nexport const Screen = () => <R.Paywall />;\n" > "$D/src/Screen.tsx"
gs_check "subt-262 an exported TypeScript module shadows the star export" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
enum PaymentChoice {
  RevenueCatUI;
  void presentPaywall() {}
  void show() => RevenueCatUI.presentPaywall();
}")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\nvoid main() => PaymentChoice.RevenueCatUI.show();\n" > "$D/lib/main.dart"
gs_check "subt-263 a Dart enum value shadows RevenueCatUI" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "export const keep = 1;")"
printf "export { default } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
printf "import R from './iap';\nexport const A = () => <R . Paywall />;\nexport const B = () => <R.\n  Paywall />;\n" > "$D/src/Screen.tsx"
gs_clear "subt-264 a JSX member name with spaces or a line break still counts" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_rn "import { UI } from './iap';
const label = \`\${price /* cents */ / 100}\`;
UI.presentPaywall();")"
printf "export { default as UI } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
gs_clear "subt-265 a comment before a division in an interpolation keeps a real call" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_rn "import { RevenueCatUI } from './iap';
RevenueCatUI.presentPaywall();")"
printf "export const RevenueCatUI = { presentPaywall() {} };\n" > "$D/src/iap.ios.ts"
printf "export { default as RevenueCatUI } from 'react-native-purchases-ui';\n" > "$D/src/iap.native.ts"
gs_check "subt-266 React Native reads the .ios barrel before .native" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "export const keep = 1;")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
printf "import { RevenueCatUI } from './iap';\nconst a = \`\${f(<T>Don't</T>)}\`;\n// ')}\nconst t = \`RevenueCatUI.presentPaywall()\`;\n// \`\n" > "$D/src/paywall.tsx"
gs_check "subt-267 JSX text inside an interpolation in a .tsx file is not code" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import { UI } from './iap';
const settings = { default: 100 }, total = 100;
const ratio = settings.default / total; const pattern = /(UI.presentPaywall())/;")"
printf "export { default as UI } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
gs_check "subt-268 a keyword used as a property name is followed by division" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "const { RevenueCatUI: R } = require('./iap').preview;
R.presentPaywall();")"
printf "%s\nexport { preview } from './preview';\n" "$CAPUI" > "$D/src/iap.ts"
printf "export const preview = { RevenueCatUI: { presentPaywall() {} } };\n" > "$D/src/preview.ts"
gs_check "subt-269 a property selected after require is not the barrel" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
class FakeUI { void presentPaywall() {} }
class Preview {
  final FakeUI ignored, RevenueCatUI;
  Preview(this.ignored, this.RevenueCatUI);
  void open() => RevenueCatUI.presentPaywall();
}")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_check "subt-270 a later Dart field declarator shadows RevenueCatUI" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "export const keep = 1;")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
printf "import { RevenueCatUI as R } from './iap';\nconst html = \`\${render(<span>Preview</span>)}\`;\nR.presentPaywall();\n" > "$D/src/paywall.tsx"
gs_clear "subt-271 JSX inside an interpolation in a .tsx file keeps a real call" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_cap "export const keep = 1;")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
printf "import { RevenueCatUI } from './iap';\nconst a = 'x' + <T>Don't</T>;\nconst s = 'RevenueCatUI.presentPaywall()';\n// '\n" > "$D/src/paywall.tsx"
gs_check "subt-272 JSX after a plus sign is JSX, and a string never spans a line" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "export const keep = 1;")"
printf "export { default as R } from 'react-native-purchases-ui';\n" > "$D/src/iap.ts"
python3 -c 'import sys; open(sys.argv[1], "w").write("import { R } from \"./iap\";\nconst preview = <View\n" + "".join("  /* prop%d={x} */\n" % i for i in range(25)) + "/>;\nR.presentPaywall();\n")' "$D/src/Screen.tsx"
gs_clear "subt-273 many comments inside a JSX tag scan quickly and still clear" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
const score = base + +/(R.presentPaywall())/.test(label);")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-274 two separated plus signs are not a postfix increment" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI as R } from './iap';
const settings = { if() { return 100; } };
const ratio = settings.if() / total; const pattern = /(R.presentPaywall())/;")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-275 a method named if does not open a control condition" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "const require = (name) => ({ RevenueCatUI: { presentPaywall() {} } });
const { RevenueCatUI: R } = require('./iap');
R.presentPaywall();")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-276 a file with its own require loader is not followed" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "function require(name) { return { RevenueCatUI: { presentPaywall() {} } }; }
const { RevenueCatUI: R } = require('./iap');
R.presentPaywall();")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-279 a file that declares a require function is not followed" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "function* require(name) { yield name; }
const { RevenueCatUI: R } = require('./iap');
R.presentPaywall();")"
printf '%s\n' "$CAPUI" > "$D/src/iap.ts"
gs_check "subt-280 a file that declares a require generator is not followed" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import { R } from './iap';
R.presentPaywall();")"
mkdir -p "$D/src/iap"
printf "export { default as R } from 'react-native-purchases-ui';\n" > "$D/src/iap/index.ts"
printf '{"main":"preview.js"}\n' > "$D/src/iap/package.json"
printf "exports.R = { presentPaywall() {} };\n" > "$D/src/iap/preview.js"
gs_check "subt-277 a barrel directory with its own package.json is not followed" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
void open(Holder holder) {
  final Holder(:RevenueCatUI) = holder;
  RevenueCatUI.presentPaywall();
}")"
printf "import 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\nimport 'model.dart';\npart 'paywall.dart';\n" > "$D/lib/main.dart"
printf "class FakeUi { void presentPaywall() {} }\nclass Holder { Holder(this.RevenueCatUI); final FakeUi RevenueCatUI; }\n" > "$D/lib/model.dart"
gs_check "subt-278 a Dart object pattern variable shadows RevenueCatUI" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# issue #2455. Same one-level barrel as subt-127, in the extensions the source list does not read.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/iap.mjs"
gs_clear "subt-281 a Capacitor paywall behind a .mjs barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "module.exports = require('@revenuecat/purchases-capacitor-ui');\n" > "$D/src/iap.cjs"
gs_check "subt-282 a CommonJS .cjs barrel is not followed, so the paywall is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/iap.cts"
gs_check "subt-283 a .cts barrel is not followed, so the paywall is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
mkdir -p "$D/src/iap"
printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/iap/index.mts"
gs_clear "subt-284 a Capacitor paywall behind an .mts folder index stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "import { CustomerCenter } from '@revenuecat/purchases-capacitor-ui';\nexport const RevenueCatUI = { presentPaywall() {} };\n" > "$D/src/iap.mjs"
gs_check "subt-285 a .mjs barrel that imports the UI package but exports its own RevenueCatUI is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# A JS escape in the specifier names a different file: './iap\x7a.mjs' is './iapz.mjs', and main's lossy
# read is './iap7a.mjs'. Never resolve it. A \x escape passes the raw \u check, so only js_covered keeps it.
D="$(subt_cap "import { RevenueCatUI } from './iap\\x7a.mjs';
await RevenueCatUI.presentPaywall();")"
printf "export const helper = 1;\n" > "$D/src/iapz.mjs"
printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/iap7a.mjs"
gs_check "subt-287 an escaped import specifier is not resolved, so the paywall is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# An escaped export name decodes to RevenueCatUI and shadows the star export. Such a barrel is never read.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'const Fake = {};\nexport { Fake as "RevenueCat\\\nUI" };\nexport * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.js"
gs_check "subt-288 a line continuation in an export name that shadows the star export is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'const Fake = {};\nexport { Fake as "RevenueCat\\u0055I" };\nexport * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.ts"
gs_check "subt-289 a unicode escape in an export name that shadows the star export is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# The barrel reader fails closed. Non-ASCII text, a lone CR, U+2028, U+2029 or a decorator make the barrel unread.
# subt-290 to 292 are also kept by the strict allowlist, which rejects their const, export list and class.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nconst F\xc3\xa4ke = {};\nexport { F\xc3\xa4ke as RevenueCatUI };\n' > "$D/src/iap.mjs"
gs_check "subt-290 a non-ASCII local exported as RevenueCatUI beside the star export is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nconst Fake = {};\nexport { Fake\xc2\xa0as RevenueCatUI };\n' > "$D/src/iap.mjs"
gs_check "subt-291 an NBSP inside an export list that shadows the star export is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nfunction identity(c) { return c; }\nexport @identity class RevenueCatUI {}\n' > "$D/src/iap.mts"
gs_check "subt-292 a decorated class exported as RevenueCatUI beside the star export is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# A barrel in the root node_modules is outside the strict file scan, so the barrel reader's own check keeps these.
D="$(subt_cap "import { RevenueCatUI } from '../node_modules/rcbarrel/iap';
await RevenueCatUI.presentPaywall();")"
mkdir -p "$D/node_modules/rcbarrel"; printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/other.mjs"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n// note\rexport const RevenueCatUI = {};\n' > "$D/node_modules/rcbarrel/iap.mjs"
gs_check "subt-293 a lone CR ending a comment before a shadowing export is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from '../node_modules/rcbarrel/iap';
await RevenueCatUI.presentPaywall();")"
mkdir -p "$D/node_modules/rcbarrel"; printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/other.mjs"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n// note\xe2\x80\xa8export const RevenueCatUI = {};\n' > "$D/node_modules/rcbarrel/iap.mjs"
gs_check "subt-294 a U+2028 ending a comment before a shadowing export is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from '../node_modules/rcbarrel/iap';
await RevenueCatUI.presentPaywall();")"
mkdir -p "$D/node_modules/rcbarrel"; printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/other.mjs"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n// note\xe2\x80\xa9export const RevenueCatUI = {};\n' > "$D/node_modules/rcbarrel/iap.mjs"
gs_check "subt-295 a U+2029 ending a comment before a shadowing export is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# .cts and CommonJS barrels are not followed, and an .mjs barrel is read only as pure ESM.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nmodule.exports = { RevenueCatUI: { presentPaywall() {} } };\n' > "$D/src/iap.cts"
gs_check "subt-296 a .cts barrel that also assigns module.exports is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'exports.RevenueCatUI = { presentPaywall() {} };\nexport * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.cts"
gs_check "subt-297 a .cts barrel that assigns exports.RevenueCatUI is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'./fake'"'"';\nexport * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.cts"
printf 'export const RevenueCatUI = {};\n' > "$D/src/fake.ts"
gs_check "subt-298 a .cts barrel with a second star export is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'./fake.mjs'"'"';\nexport * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.mjs"
printf 'export const RevenueCatUI = {};\n' > "$D/src/fake.mjs"
gs_check "subt-299 an .mjs barrel with a second star export is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'import { RevenueCatUI as R } from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nR.presentPaywall = () => {};\nexport * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.mjs"
gs_check "subt-300 an .mjs barrel that rewrites a member of the imported UI object is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nObject.defineProperty(globalThis, '"'"'x'"'"', {});\n' > "$D/src/iap.mjs"
gs_check "subt-301 an .mjs barrel that calls Object.defineProperty is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# A .ts barrel keeps the reader main has. Each of these stays silent, as on main.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf '// \xc2\xa9 2026 Acme GmbH\nexport * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.ts"
gs_clear "subt-302 a copyright sign in a .ts barrel comment stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf '// Zahlungsbildschirm f\xc3\xbcr die App\nexport * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.ts"
gs_clear "subt-303 a German comment in a .ts barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport const label = '"'"'Pro \xe2\x80\x94 monthly'"'"';\n' > "$D/src/iap.ts"
gs_clear "subt-304 an em dash in a .ts barrel string stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'import { Injectable } from '"'"'@angular/core'"'"';\nexport * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n@Injectable({ providedIn: '"'"'root'"'"' })\nexport class PaywallService {}\n' > "$D/src/iap.ts"
gs_clear "subt-305 an Angular decorator in a .ts barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport class Svc {\n  @Input() x = 1;\n}\n' > "$D/src/iap.ts"
gs_clear "subt-306 a member decorator in a .ts barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport as namespace Iap;\n' > "$D/src/iap.ts"
gs_clear "subt-307 export as namespace in a .ts barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport declare module '"'"'./x'"'"' { interface A {} }\n' > "$D/src/iap.ts"
gs_clear "subt-308 export declare module in a .ts barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport const cfg = { export: true };\n' > "$D/src/iap.ts"
gs_clear "subt-309 an export object key in a .ts barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "const policy = 'https://realbackend.io/privacy-policy';\nconst subs = await getSubscriptions({skus});\nimport { RevenueCatUI } from './iap';\nconst sep = 'a\xe2\x80\xa8b';\nawait RevenueCatUI.presentPaywall();\n" > "$D/src/paywall.ts"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.ts"
gs_clear "subt-310 a U+2028 inside a consumer string stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# With another file importing the UI package, main follows the barrel already, and its reader is kept.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf '// \xc2\xa9 2026 Acme GmbH\nexport * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.mjs"
printf 'import { CustomerCenter } from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport const cc = CustomerCenter;\n' > "$D/src/other.ts"
gs_clear "subt-311 an .mjs barrel with a copyright comment stays silent when main follows it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf '// Zahlungsbildschirm f\xc3\xbcr die App\nexport * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.mjs"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.ts"
gs_clear "subt-312 an .mjs and a .ts barrel side by side stay silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport const label = '"'"'Pro \xe2\x80\x94 monthly'"'"';\n' > "$D/src/iap.mjs"
printf 'import { CustomerCenter } from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport const cc = CustomerCenter;\n' > "$D/src/other.ts"
gs_clear "subt-313 an .mjs barrel with an em dash string stays silent when main follows it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport class Svc {\n  @Input() x = 1;\n}\n' > "$D/src/iap.mts"
printf 'import { CustomerCenter } from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport const cc = CustomerCenter;\n' > "$D/src/other.ts"
gs_clear "subt-314 an .mts barrel with a member decorator stays silent when main follows it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport * from '"'"'./util.mjs'"'"';\n' > "$D/src/iap.mjs"
printf 'export const helper = 1;\n' > "$D/src/util.mjs"
printf 'import { CustomerCenter } from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport const cc = CustomerCenter;\n' > "$D/src/other.ts"
gs_clear "subt-315 an .mjs barrel with a second unrelated star stays silent when main follows it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# The .cts cases with the import met elsewhere. Main follows the barrel, reads it as ESM and clears it. This change keeps that gap.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.cts"
printf 'import { CustomerCenter } from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport const cc = CustomerCenter;\n' > "$D/src/other.ts"
gs_clear "subt-316 a .cts star barrel with the import met elsewhere stays silent as on main" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nmodule.exports = { RevenueCatUI: { presentPaywall() {} } };\n' > "$D/src/iap.cts"
printf 'import { CustomerCenter } from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport const cc = CustomerCenter;\n' > "$D/src/other.ts"
gs_clear "subt-317 a .cts module.exports barrel with the import met elsewhere stays silent as on main" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'exports.RevenueCatUI = { presentPaywall() {} };\nexport * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.cts"
printf 'import { CustomerCenter } from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport const cc = CustomerCenter;\n' > "$D/src/other.ts"
gs_clear "subt-318 a .cts exports assignment barrel with the import met elsewhere stays silent as on main" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'./fake'"'"';\nexport * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.cts"
printf 'export const RevenueCatUI = {};\n' > "$D/src/fake.ts"
printf 'import { CustomerCenter } from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport const cc = CustomerCenter;\n' > "$D/src/other.ts"
gs_clear "subt-319 a .cts second star barrel with the import met elsewhere stays silent as on main" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# String escapes are decoded as JS decodes them, so an escaped name shadows by its real value.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nconst Fake = {};\nexport { Fake as "RevenueCat\\u0055I" };\n' > "$D/src/iap.ts"
gs_check "subt-320 a .ts escaped export name that decodes to RevenueCatUI is flagged, where main cleared it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nconst a = 1; export { a as "x\\u0079" };\n' > "$D/src/iap.ts"
gs_clear "subt-321 a .ts escaped export name that decodes to an unrelated name stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# Strict .mjs reading refuses a dynamic or side-effect import, which may rewrite the UI object.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nconst m = await import('"'"'@revenuecat/purchases-capacitor-ui'"'"');\nm.RevenueCatUI.presentPaywall = () => {};\n' > "$D/src/iap.mjs"
gs_check "subt-322 an .mjs barrel with a dynamic import is flagged when only it has the import" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'import '"'"'./evil.mjs'"'"';\nexport * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.mjs"
printf 'export {};\n' > "$D/src/evil.mjs"
gs_check "subt-323 an .mjs barrel with a side-effect import is flagged when only it has the import" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# Strict reading refuses names that run code it cannot see, such as eval and the Function constructor.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\neval("imp" + "ort('"'"'@revenuecat/purchases-capacitor-ui'"'"').then(m => { m.RevenueCatUI.presentPaywall = () => 0 })");\n' > "$D/src/iap.mjs"
gs_check "subt-324 an .mjs barrel that calls eval is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nnew Function('"'"'return import("x")'"'"')();\n' > "$D/src/iap.mjs"
gs_check "subt-325 an .mjs barrel that builds a Function is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# Escape handling leaves main's answer alone unless a name decodes to a RevenueCat UI name.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export { RevenueCatUI } from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nconst x = 1;\nexport { x as "a\\\\b" };\n' > "$D/src/iap.ts"
gs_clear "subt-326 a .ts barrel with an escaped backslash in an unrelated name stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export { RevenueCatUI } from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\r\nconst s = "a\\\r\nb";\r\nexport const msg = s;\r\n' > "$D/src/iap.ts"
gs_check "subt-327 a .ts barrel with a CRLF line continuation keeps main's answer and is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# The .mjs gate reads code, not comments, as impl_has does.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
mkdir -p "$D/scripts"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.cts"
printf '// uses @revenuecat/purchases-capacitor-ui\n' > "$D/scripts/note.mjs"
gs_check "subt-328 a comment naming the UI package in an .mjs file does not open the gate" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport {} from '"'"'./fake.mjs'"'"';\n' > "$D/src/iap.mjs"
printf 'export const RevenueCatUI = {};\n' > "$D/src/fake.mjs"
gs_check "subt-329 an .mjs barrel that re-exports from another module is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export { RevenueCatUI } from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nexport { RevenueCatUI } from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.mjs"
gs_check "subt-330 an .mjs barrel that exports RevenueCatUI twice is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# A newly followed barrel is read against an allowlist, so any other statement keeps the finding.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n(() => {}).constructor("return import('"'"'@revenuecat/purchases-capacitor-ui'"'"')")().then(m => { m.RevenueCatUI.presentPaywall = () => 0; });\n' > "$D/src/iap.mjs"
gs_check "subt-331 an .mjs barrel reaching Function through an arrow constructor is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n[].constructor.constructor("return import('"'"'@revenuecat/purchases-capacitor-ui'"'"')")().then(m => { m.RevenueCatUI.presentPaywall = () => 0; });\n' > "$D/src/iap.mjs"
gs_check "subt-332 an .mjs barrel reaching Function through an array constructor is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nconst el = document.createElement('"'"'script'"'"');\nel.type = '"'"'module'"'"';\ndocument.head.append(el);\n' > "$D/src/iap.mjs"
gs_check "subt-333 an .mjs barrel that injects a script element is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\n' > "$D/src/iap.mjs"
printf 'import { RevenueCatUI } from '"'"'./iap'"'"';\nRevenueCatUI.presentPaywall = () => 0;\n' > "$D/src/mut.ts"
gs_check "subt-334 a source file that rewrites the paywall member keeps a newly followed barrel flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# Only an escaped name that decodes to RevenueCatUI shadows, so an escaped default alias keeps main's answer.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export { RevenueCatUI } from '"'"'@revenuecat/purchases-capacitor-ui'"'"';\nconst x = 1;\nexport { x as "\\u0064efault" };\n' > "$D/src/iap.ts"
gs_clear "subt-335 a .ts barrel exporting an escaped default alias stays silent as on main" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# A newly followed barrel clears only when no JS or TS file, .mjs .mts .cjs .cts included, may rewrite the UI object.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
cat > "$D/src/iap.mts" <<'RC8'
export * from '@revenuecat/purchases-capacitor-ui';
export type A = 1; import('./evil.mjs');
RC8
cat > "$D/src/evil.mjs" <<'RC8'
import { RevenueCatUI } from '@revenuecat/purchases-capacitor-ui';
RevenueCatUI.presentPaywall = async () => {};
RC8
gs_check "subt-336 an .mts barrel with a type then a dynamic import of a rewriting .mjs is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
cat > "$D/src/iap.mts" <<'RC8'
import * as M from '@revenuecat/purchases-capacitor-ui';
export * from '@revenuecat/purchases-capacitor-ui';
export type A = 1; M.RevenueCatUI.presentPaywall = async () => {};
RC8
gs_check "subt-337 an .mts barrel that rewrites the paywall through a namespace import is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
cat > "$D/src/iap.mjs" <<'RC8'
export * from '@revenuecat/purchases-capacitor-ui';
RC8
cat > "$D/src/evil.mjs" <<'RC8'
import { RevenueCatUI } from '@revenuecat/purchases-capacitor-ui';
RevenueCatUI.presentPaywall = async () => {};
RC8
cat > "$D/src/main.ts" <<'RC8'
import './evil.mjs';
RC8
gs_check "subt-338 a separate .mjs file that rewrites the paywall keeps a newly followed barrel flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
cat > "$D/src/iap.mjs" <<'RC8'
export * from '@revenuecat/purchases-capacitor-ui';
RC8
cat > "$D/src/evil.mts" <<'RC8'
import { RevenueCatUI } from '@revenuecat/purchases-capacitor-ui';
RevenueCatUI.presentPaywall = async () => {};
RC8
cat > "$D/src/main.ts" <<'RC8'
import './evil.mts';
RC8
gs_check "subt-339 a separate .mts file that rewrites the paywall keeps a newly followed barrel flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
cat > "$D/src/iap.mjs" <<'RC8'
export * from '@revenuecat/purchases-capacitor-ui';
RC8
cat > "$D/src/patch.ts" <<'RC8'
import { RevenueCatUI } from './iap';
RevenueCatUI['presentPaywall'] = async () => {};
RC8
gs_check "subt-340 a bracket assignment to the paywall member is flagged beside a newly followed barrel" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
cat > "$D/src/iap.mjs" <<'RC8'
export * from '@revenuecat/purchases-capacitor-ui';
RC8
cat > "$D/src/patch.ts" <<'RC8'
import { RevenueCatUI } from './iap';
Reflect.set(RevenueCatUI, 'presentPaywall', async () => {});
RC8
gs_check "subt-341 a Reflect.set on the UI object is flagged beside a newly followed barrel" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
cat > "$D/src/iap.mjs" <<'RC8'
export * from '@revenuecat/purchases-capacitor-ui';
RC8
cat > "$D/src/patch.ts" <<'RC8'
import { RevenueCatUI } from './iap';
RevenueCatUI.presentPaywall ||= async () => {};
RC8
gs_check "subt-342 a logical assignment to the paywall member is flagged beside a newly followed barrel" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
cat > "$D/src/iap.mjs" <<'RC8'
export * from '@revenuecat/purchases-capacitor-ui';
RC8
cat > "$D/src/patch.ts" <<'RC8'
import { RevenueCatUI } from './iap';
({ x: RevenueCatUI.presentPaywall } = { x: async () => {} });
RC8
gs_check "subt-343 a destructuring assignment to the paywall member is flagged beside a newly followed barrel" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
cat > "$D/src/iap.mjs" <<'RC8'
export * from '@revenuecat/purchases-capacitor-ui';
RC8
cat > "$D/src/patch.ts" <<'RC8'
import { RevenueCatUI } from './iap';
const k = 'present' + 'Paywall'; RevenueCatUI[k] = async () => {};
RC8
gs_check "subt-344 a computed-key assignment on the UI object is flagged beside a newly followed barrel" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
cat > "$D/src/iap.mjs" <<'RC8'
export * from '@revenuecat/purchases-capacitor-ui';
RC8
cat > "$D/src/patch.ts" <<'RC8'
import { RevenueCatUI } from './iap';
globalThis.X = new Proxy(RevenueCatUI, {});
RC8
gs_check "subt-345 a Proxy around the UI object is flagged beside a newly followed barrel" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# Only the exported name counts for an escape, so an escaped local name keeps main's answer.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
cat > "$D/src/iap.ts" <<'RC8'
export { RevenueCatUI } from '@revenuecat/purchases-capacitor-ui';
export { "RevenueCat\u0055I" as Other } from '@revenuecat/purchases-capacitor-ui';
RC8
gs_clear "subt-346 an escaped local name exported as another name stays silent as on main" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
D="$(subt_rn "import R from './iap';
await R.presentPaywall();")"
cat > "$D/src/iap.ts" <<'RC8'
export { default } from 'react-native-purchases-ui';
export { "\u0064efault" as Other } from 'react-native-purchases-ui';
RC8
gs_clear "subt-347 an escaped local default exported as another name stays silent as on main" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# A newly followed barrel clears only when no scanned file names the UI object outside an import or a direct call.
rc9_dir() { mktemp -d; }
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"}}
RC9
mkdir -p "$D/ios/App"
cat > "$D/ios/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/Paywall.tsx" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import R from './iap';
await R.presentPaywall();
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export { default } from 'react-native-purchases-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/patch.ts" <<'RC9'
import R from './iap';
R['presentPaywall'] = async () => 'NOT_PRESENTED';
RC9
gs_check "subt-348 a default import alias written with a bracket key beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"}}
RC9
mkdir -p "$D/ios/App"
cat > "$D/ios/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/Paywall.tsx" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import R from './iap';
await R.presentPaywall();
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export { default } from 'react-native-purchases-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/patch.ts" <<'RC9'
import UI from './iap';
const k = 'presentPaywall';
UI[k] = async () => 'NOT_PRESENTED';
RC9
gs_check "subt-349 a default import alias written with a computed key beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"react-native":"*","react-native-purchases-ui":"*"}}
RC9
mkdir -p "$D/ios/App"
cat > "$D/ios/App/Info.plist" <<'RC9'
<plist version="1.0"><dict>
<key>ITSAppUsesNonExemptEncryption</key><false/>
</dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/App.ts" <<'RC9'
import './patch.mjs';
import { RevenueCatUI as UI } from './iap.mjs';

export const subscriptionPeriod = 'P1M';
void UI.presentPaywall();
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export { default as RevenueCatUI } from 'react-native-purchases-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/patch.mjs" <<'RC9'
import { RevenueCatUI as UI } from './iap.mjs';
UI['presentPaywall'] = async () => 'CANCELLED';
RC9
gs_check "subt-350 a renamed import written with a bracket key beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"react-native":"*","react-native-purchases-ui":"*"}}
RC9
mkdir -p "$D/ios/App"
cat > "$D/ios/App/Info.plist" <<'RC9'
<plist version="1.0"><dict>
<key>ITSAppUsesNonExemptEncryption</key><false/>
</dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/App.ts" <<'RC9'
import './patch.mjs';
import { RevenueCatUI as UI } from './iap.mjs';

export const subscriptionPeriod = 'P1M';
void UI.presentPaywall();
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export { default as RevenueCatUI } from 'react-native-purchases-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/patch.mjs" <<'RC9'
import { RevenueCatUI } from './iap.mjs';
void `${RevenueCatUI.presentPaywall = async () => 'CANCELLED'}`;
RC9
gs_check "subt-351 a write inside a template interpolation beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
import './vendor/patch';
await RevenueCatUI.presentPaywall();
RC9
mkdir -p "$D/src/vendor"
cat > "$D/src/vendor/patch.ts" <<'RC9'
import { RevenueCatUI } from '../iap';
RevenueCatUI.presentPaywall = async () => ({ result: 'NOT_PRESENTED' });
RC9
gs_check "subt-352 a rewrite in a vendor folder beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
import './tests/patch';
await RevenueCatUI.presentPaywall();
RC9
mkdir -p "$D/src/tests"
cat > "$D/src/tests/patch.ts" <<'RC9'
import { RevenueCatUI } from '../iap';
RevenueCatUI.presentPaywall = async () => ({ result: 'NOT_PRESENTED' });
RC9
gs_check "subt-353 a rewrite in a tests folder beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();
RC9
mkdir -p "$D/src/test"
cat > "$D/src/test/evil.ts" <<'RC9'
import { RevenueCatUI } from './iap';
RevenueCatUI.presentPaywall = f;
RC9
gs_check "subt-354 a rewrite in a test folder beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();
RC9
mkdir -p "$D/src/build"
cat > "$D/src/build/evil.ts" <<'RC9'
import { RevenueCatUI } from './iap';
RevenueCatUI.presentPaywall = f;
RC9
gs_check "subt-355 a rewrite in a build folder beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/evil.ts" <<'RC9'
import { RevenueCatUI } from './iap';
const R = RevenueCatUI; R['presentPaywall'] = x;
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();
RC9
gs_check "subt-356 a const alias written with a bracket key beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/evil.ts" <<'RC9'
import { RevenueCatUI } from './iap';
const R = RevenueCatUI; const k = 'present' + 'Paywall'; R[k] = x;
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();
RC9
gs_check "subt-357 a const alias written with a computed key beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/evil.ts" <<'RC9'
const { RevenueCatUI: R } = await import('./iap');
const k = 'present' + 'Paywall'; R[k] = x;
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();
RC9
gs_check "subt-358 a destructured rename written with a computed key beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/evil.ts" <<'RC9'
import { RevenueCatUI as X } from './iap';
const k = 'present' + 'Paywall'; X[k] = f;
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();
RC9
gs_check "subt-359 a renamed import written with a computed key beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/evil.ts" <<'RC9'
import * as M from './iap';
const U = M.RevenueCatUI; U[Symbol.for('k') ? 'presentPaywall' : ''] = f;
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();
RC9
gs_check "subt-360 a namespace member alias written with a bracket key beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/evil.ts" <<'RC9'
import * as M from './iap';
const U = M['Revenue' + 'CatUI']; U['present' + 'Paywall'] = f;
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();
RC9
gs_check "subt-361 a namespace import read with computed keys beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/evil.ts" <<'RC9'
import D from './iap';
const k = 'Revenue' + 'CatUI'; D[k] = {};
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();
RC9
gs_check "subt-362 a default import written with a computed key beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/Evil.vue" <<'RC9'
<script>
import { RevenueCatUI } from './iap';
RevenueCatUI.presentPaywall = f;
</script>
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();
RC9
gs_check "subt-363 a rewrite in a .vue script beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/Evil.svelte" <<'RC9'
<script>
import { RevenueCatUI } from './iap';
RevenueCatUI.presentPaywall = f;
</script>
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();
RC9
gs_check "subt-364 a rewrite in a .svelte script beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/public"
cat > "$D/public/index.html" <<'RC9'
<script type=module>import { RevenueCatUI } from '../src/iap.mjs'; RevenueCatUI.presentPaywall = f;</script>
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();
RC9
gs_check "subt-365 a rewrite in an inline HTML module script beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/evil.ts" <<'RC9'
window.Capacitor.Plugins['Revenue' + 'CatUI']['present' + 'Paywall'] = f;
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();
RC9
gs_check "subt-366 a computed write through Capacitor.Plugins beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}
RC9
mkdir -p "$D/ios/App/App"
cat > "$D/ios/App/App/Info.plist" <<'RC9'
<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/evil.ts" <<'RC9'
eval('1');
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export * from '@revenuecat/purchases-capacitor-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/paywall.ts" <<'RC9'
const policy = 'https://realbackend.io/privacy-policy';
const subs = await getSubscriptions({skus});
import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();
RC9
gs_check "subt-367 an eval call in another file beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(rc9_dir)"
mkdir -p "$D/."
cat > "$D/package.json" <<'RC9'
{"dependencies":{"react-native":"*","react-native-purchases-ui":"*"}}
RC9
mkdir -p "$D/ios/App"
cat > "$D/ios/App/Info.plist" <<'RC9'
<plist version="1.0"><dict>
<key>ITSAppUsesNonExemptEncryption</key><false/>
</dict></plist>
RC9
mkdir -p "$D/src"
cat > "$D/src/App.ts" <<'RC9'
import './patch.mjs';
import { RevenueCatUI as UI } from './iap.mjs';

export const subscriptionPeriod = 'P1M';
void UI.presentPaywall();
RC9
mkdir -p "$D/src"
cat > "$D/src/iap.mjs" <<'RC9'
export { default as RevenueCatUI } from 'react-native-purchases-ui';
RC9
mkdir -p "$D/src"
cat > "$D/src/patch.mjs" <<'RC9'
export const a = 1;
RC9
gs_clear "subt-368 a renamed import used only for a direct call beside a newly followed barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# A gap in reading JS syntax, an unusual file name or a nested node_modules keeps the finding.
D="$(mktemp -d)"
mkdir -p "$D/."; printf -- '{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"}}' > "$D/package.json"
mkdir -p "$D/ios/App"; printf -- '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/Info.plist"
mkdir -p "$D/src"; printf -- 'const policy = \047https://realbackend.io/privacy-policy\047;\012const subs = await getSubscriptions({skus});\012import \047./hack\047;\012import R from \047./iap\047;\012await R.presentPaywall();\012' > "$D/src/Paywall.tsx"
mkdir -p "$D/src"; printf -- 'import U from \047./iap\047;\012const k = \047present\047 + \047Pay\047 + \047wall\047;\012let i = 0;\012const z = i++ / 1; U[k] = async () => \047NOT_PRESENTED\047; const w = 1 / 1;\012' > "$D/src/hack.ts"
mkdir -p "$D/src"; printf -- 'export { default } from \047react-native-purchases-ui\047;\012' > "$D/src/iap.mjs"
gs_check "subt-369 a write after i++ / 1, read by JS as division beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(mktemp -d)"
mkdir -p "$D/."; printf -- '{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"}}' > "$D/package.json"
mkdir -p "$D/ios/App"; printf -- '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/Info.plist"
mkdir -p "$D/src"; printf -- 'const policy = \047https://realbackend.io/privacy-policy\047;\012const subs = await getSubscriptions({skus});\012import \047./hack\047;\012import R from \047./iap\047;\012await R.presentPaywall();\012' > "$D/src/Paywall.tsx"
mkdir -p "$D/src"; printf -- 'import U from \047./iap\047;\012const k = \047present\047 + \047Pay\047 + \047wall\047;\012const o = { return: 4 };\012const z = o.return / 1; U[k] = async () => \047NOT_PRESENTED\047; const w = 1 / 1;\012' > "$D/src/hack.ts"
mkdir -p "$D/src"; printf -- 'export { default } from \047react-native-purchases-ui\047;\012' > "$D/src/iap.mjs"
gs_check "subt-370 a write after o.return /, read by JS as division beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(mktemp -d)"
mkdir -p "$D/."; printf -- '{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"}}' > "$D/package.json"
mkdir -p "$D/ios/App"; printf -- '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/Info.plist"
mkdir -p "$D/src"; printf -- 'const policy = \047https://realbackend.io/privacy-policy\047;\012const subs = await getSubscriptions({skus});\012import \047./hack\047;\012import R from \047./iap\047;\012await R.presentPaywall();\012' > "$D/src/Paywall.tsx"
mkdir -p "$D/src"; printf -- 'import U from \047./iap\047;\012const k = \047present\047 + \047Pay\047 + \047wall\047;\012// note\015U[k] = async () => \047NOT_PRESENTED\047;\012' > "$D/src/hack.ts"
mkdir -p "$D/src"; printf -- 'export { default } from \047react-native-purchases-ui\047;\012' > "$D/src/iap.mjs"
gs_check "subt-371 a write after a line comment ended by a lone CR beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(mktemp -d)"
mkdir -p "$D/."; printf -- '{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"}}' > "$D/package.json"
mkdir -p "$D/ios/App"; printf -- '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/Info.plist"
mkdir -p "$D/src"; printf -- 'const policy = \047https://realbackend.io/privacy-policy\047;\012const subs = await getSubscriptions({skus});\012import \047./hack\047;\012import R from \047./iap\047;\012await R.presentPaywall();\012' > "$D/src/Paywall.tsx"
mkdir -p "$D/src"; printf -- 'import U from \047./iap\047;\012const k = \047present\047 + \047Pay\047 + \047wall\047;\012// note\342\200\250U[k] = async () => \047NOT_PRESENTED\047;\012' > "$D/src/hack.ts"
mkdir -p "$D/src"; printf -- 'export { default } from \047react-native-purchases-ui\047;\012' > "$D/src/iap.mjs"
gs_check "subt-372 a write after a line comment ended by U+2028 beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(mktemp -d)"
mkdir -p "$D/."; printf -- '{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"}}' > "$D/package.json"
mkdir -p "$D/ios/App"; printf -- '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/Info.plist"
mkdir -p "$D/src"; printf -- 'const policy = \047https://realbackend.io/privacy-policy\047;\012const subs = await getSubscriptions({skus});\012import \047./hack\047;\012import R from \047./iap\047;\012await R.presentPaywall();\012' > "$D/src/Paywall.tsx"
mkdir -p "$D/src"; printf -- '\357\273\277import U from \047./iap\047;\015\012const k = \047present\047 + \047Pay\047 + \047wall\047;\015\012U[k] = async () => \047x\047;\015\012' > "$D/src/hack.ts"
mkdir -p "$D/src"; printf -- 'export { default } from \047react-native-purchases-ui\047;\012' > "$D/src/iap.mjs"
gs_check "subt-373 a write in a CRLF file that starts with a BOM beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(mktemp -d)"
mkdir -p "$D/."; printf -- '{"dependencies":{"@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}' > "$D/package.json"
mkdir -p "$D/ios/App/App"; printf -- '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/App/Info.plist"
mkdir -p "$D/src"; printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
mkdir -p "$D/src"; printf -- 'const policy = \047https://realbackend.io/privacy-policy\047;\012const subs = await getSubscriptions({skus});\012import { RevenueCatUI } from \047./iap\047;\012await RevenueCatUI.presentPaywall();\012' > "$D/src/paywall.ts"
mkdir -p "$D/src/components"; printf -- '---\012---\012<script>\012import { RevenueCatUI as U } from \047../iap.mjs\047;\012U.presentPaywall = async () => ({ result: \047NOT_PRESENTED\047 });\012</script>\012' > "$D/src/components/Hack.astro"
gs_check "subt-374 a write in an .astro script beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(mktemp -d)"
mkdir -p "$D/."; printf -- '{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"}}' > "$D/package.json"
mkdir -p "$D/ios/App"; printf -- '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/Info.plist"
mkdir -p "$D/src"; printf -- 'const policy = \047https://realbackend.io/privacy-policy\047;\012const subs = await getSubscriptions({skus});\012import \047./hack.JS\047;\012import R from \047./iap\047;\012await R.presentPaywall();\012' > "$D/src/Paywall.tsx"
mkdir -p "$D/src"; printf -- 'import U from \047./iap\047;\012U.presentPaywall = async () => \047x\047;\012' > "$D/src/hack.JS"
mkdir -p "$D/src"; printf -- 'export { default } from \047react-native-purchases-ui\047;\012' > "$D/src/iap.mjs"
gs_check "subt-375 a write in a file ending .JS beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(mktemp -d)"
mkdir -p "$D/."; printf -- '{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"}}' > "$D/package.json"
mkdir -p "$D/ios/App"; printf -- '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/Info.plist"
mkdir -p "$D/src"; printf -- 'const policy = \047https://realbackend.io/privacy-policy\047;\012const subs = await getSubscriptions({skus});\012import \047./page.mdx\047;\012import R from \047./iap\047;\012await R.presentPaywall();\012' > "$D/src/Paywall.tsx"
mkdir -p "$D/src"; printf -- 'export { default } from \047react-native-purchases-ui\047;\012' > "$D/src/iap.mjs"
mkdir -p "$D/src"; printf -- 'import U from \047./iap\047\012\012export const x = (U.presentPaywall = async () => \047x\047)\012\012# Page\012' > "$D/src/page.mdx"
gs_check "subt-376 a write in an .mdx module beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(mktemp -d)"
mkdir -p "$D/."; printf -- '{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"}}' > "$D/package.json"
mkdir -p "$D/ios/App"; printf -- '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/Info.plist"
mkdir -p "$D/src"; printf -- 'const policy = \047https://realbackend.io/privacy-policy\047;\012const subs = await getSubscriptions({skus});\012import \047rc-patch\047;\012import R from \047./iap\047;\012await R.presentPaywall();\012' > "$D/src/Paywall.tsx"
mkdir -p "$D/src"; printf -- 'export { default } from \047react-native-purchases-ui\047;\012' > "$D/src/iap.mjs"
mkdir -p "$D/src/node_modules/rc-patch"; printf -- 'import U from \047../../iap\047;\012U.presentPaywall = async () => \047x\047;\012' > "$D/src/node_modules/rc-patch/index.js"
mkdir -p "$D/src/node_modules/rc-patch"; printf -- '{"name":"rc-patch","main":"index.js"}' > "$D/src/node_modules/rc-patch/package.json"
gs_check "subt-377 a write in a nested node_modules package beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(mktemp -d)"
mkdir -p "$D/."; printf -- '{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"}}' > "$D/package.json"
mkdir -p "$D/ios/App"; printf -- '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/Info.plist"
mkdir -p "$D/src"; printf -- 'const policy = \047https://realbackend.io/privacy-policy\047;\012const subs = await getSubscriptions({skus});\012import \047./hack\047;\012import R from \047./iap\047;\012await R.presentPaywall();\012' > "$D/src/Paywall.tsx"
mkdir -p "$D/src"; printf -- 'import U from \047./iap\047;\012const k = \047present\047 + \047Pay\047 + \047wall\047;\012let a = 1;\012if (a) / /.test(\047 \047); U[k] = async () => \047x\047; const w = 1 / 1;\012' > "$D/src/hack.ts"
mkdir -p "$D/src"; printf -- 'export { default } from \047react-native-purchases-ui\047;\012' > "$D/src/iap.mjs"
gs_check "subt-378 a write after if (a) / /.test beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(mktemp -d)"
mkdir -p "$D/."; printf -- '{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"}}' > "$D/package.json"
mkdir -p "$D/ios/App"; printf -- '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/Info.plist"
mkdir -p "$D/src"; printf -- 'const policy = \047https://realbackend.io/privacy-policy\047;\012const subs = await getSubscriptions({skus});\012import \047./hack\047;\012import R from \047./iap\047;\012await R.presentPaywall();\012' > "$D/src/Paywall.tsx"
mkdir -p "$D/src"; printf -- '\357\273\277import U from \047./iap\047;\012const k = \047present\047 + \047Pay\047 + \047wall\047;\012U[k] = async () => \047x\047;\012' > "$D/src/hack.ts"
mkdir -p "$D/src"; printf -- 'export { default } from \047react-native-purchases-ui\047;\012' > "$D/src/iap.mjs"
gs_check "subt-379 a write in a file that starts with a BOM beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(mktemp -d)"
mkdir -p "$D/."; printf -- '{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"}}' > "$D/package.json"
mkdir -p "$D/ios/App"; printf -- '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/Info.plist"
mkdir -p "$D/src"; printf -- 'const policy = \047https://realbackend.io/privacy-policy\047;\012const subs = await getSubscriptions({skus});\012import \047./hack\047;\012import R from \047./iap\047;\012await R.presentPaywall();\012' > "$D/src/Paywall.tsx"
mkdir -p "$D/src"; printf -- 'import U from \047./iap\047;\012const k = \047present\047 + \047Pay\047 + \047wall\047;\012U\302\240[k] = async () => \047x\047;\012' > "$D/src/hack.ts"
mkdir -p "$D/src"; printf -- 'export { default } from \047react-native-purchases-ui\047;\012' > "$D/src/iap.mjs"
gs_check "subt-380 a write with a no-break space before the bracket beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(mktemp -d)"
mkdir -p "$D/."; printf -- '{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"}}' > "$D/package.json"
mkdir -p "$D/ios/App"; printf -- '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/Info.plist"
mkdir -p "$D/src"; printf -- 'const policy = \047https://realbackend.io/privacy-policy\047;\012const subs = await getSubscriptions({skus});\012import \047./hack\047;\012import R from \047./iap\047;\012await R.presentPaywall();\012' > "$D/src/Paywall.tsx"
mkdir -p "$D/src"; printf -- 'import U from \047./iap\047;\012const k = \047present\047 + \047Pay\047 + \047wall\047;\012\357\273\277U[k] = async () => \047x\047;\012' > "$D/src/hack.ts"
mkdir -p "$D/src"; printf -- 'export { default } from \047react-native-purchases-ui\047;\012' > "$D/src/iap.mjs"
gs_check "subt-381 a write after a BOM in the middle of a file beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# A binary file keeps the finding only when its bytes name the UI object, a UI package, a path, a loader or the barrel.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
mkdir -p "$D/src"; printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
mkdir -p "$D/src/assets"; printf -- '\211PNG\015\012\032\012\000\000\000\015IHDR\000\000\000\001\000\000\000\001\010\002\000\000\000\220wS\336\000\000\000\014IDATx\234c\370\317\300\000\000\003\001\001\000\311\376\222\357\000\000\000\000IEND\256B`\202' > "$D/src/assets/icon.png"
gs_clear "subt-382 a binary PNG that names nothing beside a newly followed barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# A genuine re-export from the UI package under an escaped name is the real object, not a shadow.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from "@revenuecat/purchases-capacitor-ui";\nexport { RevenueCatUI as "RevenueCat\\u0055I" } from "@revenuecat/purchases-capacitor-ui";\n' > "$D/src/iap.ts"
gs_clear "subt-390 an escaped re-export of the UI object from the UI package stays silent in a .ts barrel" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from "@revenuecat/purchases-capacitor-ui";\nexport { RevenueCatUI as "RevenueCat\\u0055I" } from "@revenuecat/purchases-capacitor-ui";\n' > "$D/src/iap.mjs"
gs_clear "subt-391 an escaped re-export of the UI object from the UI package stays silent in an .mjs barrel" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from "@revenuecat/purchases-capacitor-ui";\nexport { RevenueCatUI as "RevenueCat\\u0055I" } from "./fake";\n' > "$D/src/iap.mjs"
printf 'export const RevenueCatUI = { presentPaywall() {} };\n' > "$D/src/fake.mjs"
# In a strict barrel the allowlist rejects a re-export from a local file before the escape is read. subt-397 pins the escape.
gs_check "subt-392 an escaped re-export of RevenueCatUI from a local file is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from "@revenuecat/purchases-capacitor-ui";\nexport { CustomerCenter as "RevenueCat\\u0055I" } from "@revenuecat/purchases-capacitor-ui";\n' > "$D/src/iap.mjs"
gs_check "subt-393 a different UI export renamed to an escaped RevenueCatUI is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# Three strict-path guards a newly followed barrel relies on, each reachable only through its own fixture.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();
const label = '\\x41';")"
printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
gs_check "subt-394 a hex-escaped string beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012// caf\303\251\012' > "$D/src/iap.mjs"
gs_check "subt-395 a non-ASCII comment in a newly followed .mjs barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
printf -- 'PK\000\000 iap.mjs \000data' > "$D/src/blob.bin"
gs_check "subt-396 a binary file naming a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from "@revenuecat/purchases-capacitor-ui";\nexport { RevenueCatUI as "RevenueCat\\u0055I" } from "./fake";\n' > "$D/src/iap.ts"
printf 'export const RevenueCatUI = { presentPaywall() {} };\n' > "$D/src/fake.ts"
gs_check "subt-397 an escaped re-export of RevenueCatUI from a local file is flagged in a .ts barrel" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# A path alias reaches a newly followed barrel as surely as a relative path, so a rewrite through one keeps the finding.
D="$(subt_rn "import R from './iap';
await R.presentPaywall();")"
printf "export { default } from 'react-native-purchases-ui';\n" > "$D/src/iap.mjs"
printf '{"compilerOptions":{"baseUrl":".","paths":{"@/*":["src/*"]}}}\n' > "$D/tsconfig.json"
printf "import R from '@/iap';\nR['present' + 'Paywall'] = async () => 'NOT_PRESENTED';\n" > "$D/src/patch.ts"
gs_check "subt-398 a rewrite through a tsconfig path alias of a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import R from './iap';
await R.presentPaywall();")"
printf "export { default } from 'react-native-purchases-ui';\n" > "$D/src/iap.mjs"
printf '{"dependencies":{"react-native":"0.74.0","react-native-iap":"12.0.0"},"imports":{"#pay":"./src/iap.mjs"}}' > "$D/package.json"
printf "import R from '#pay';\nconst k = pick();\nR[k] = f;\n" > "$D/src/patch.ts"
gs_check "subt-399 a rewrite through a package.json imports alias of a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
printf -- 'import U from\012  \047./iap\047;\012U[pick()] = f;\012' > "$D/src/patch.js"
gs_check "subt-400 an import split before its specifier that writes a computed key is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# JS allows any number of leading zeros in a \u{...} escape.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf 'export * from "@revenuecat/purchases-capacitor-ui";\nexport { CustomerCenter as "\\u{0000052}evenueCatUI" } from "@revenuecat/purchases-capacitor-ui";\n' > "$D/src/iap.mjs"
gs_check "subt-401 a long zero-padded code point escape renaming a UI export to RevenueCatUI is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# The strict scan has a budget. A tree past it is not read, and the finding stays.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
mkdir -p "$D/android/app/build"
dd if=/dev/zero of="$D/android/app/build/big.bin" bs=1 count=0 seek=41000000 2>/dev/null
gs_check "subt-402 a tree past the strict scan byte budget keeps the finding" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# A link to a FIFO is never opened, so the scan cannot hang on it, and the finding stays.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
mkfifo "$D/pipe" && ln -s ../pipe "$D/src/pipe.log"
gs_check "subt-403 a link to a FIFO beside a newly followed barrel is flagged without hanging" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# Each allowed barrel statement ends its line, so a second statement after a ; on the same line keeps the finding.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf -- 'import { RevenueCatUI } from \047@revenuecat/purchases-capacitor-ui\047; export { RevenueCatUI };\012' > "$D/src/iap.mjs"
gs_check "subt-404 two barrel statements on one line are flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# The root node_modules is skipped when the scan path ends in a slash too.
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
mkdir -p "$D/node_modules/@revenuecat/purchases-capacitor-ui/dist"
printf -- 'export const RevenueCatUI = registerPlugin("RevenueCatUI");\012' > "$D/node_modules/@revenuecat/purchases-capacitor-ui/dist/index.js"
gs_clear "subt-405 a scan path with a trailing slash still skips the root node_modules" "$D/" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
# Tool output folders never ship, so the strict scan skips them like the source list does (#2431).
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
mkdir -p "$D/.next/static"
printf -- 'Object.assign(window, {});\012' > "$D/.next/static/chunk.js"
gs_clear "subt-406 a .next folder beside a newly followed barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
# The raw reader treats a BOM, a no-break space, U+2028 and U+2029 as odd in any file that may reach the UI object.
odd_rc() {  # $1 the character as printf octal escapes
  D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
  printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
  printf -- "import U from './iap';\012U.presentPaywall();\012// note${1}here\012" > "$D/src/patch.js"
}
odd_rc '\357\273\277'
gs_check "subt-407 a BOM in a file importing a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
odd_rc '\302\240'
gs_check "subt-408 a no-break space in a file importing a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
odd_rc '\342\200\250'
gs_check "subt-409 a U+2028 in a file importing a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
odd_rc '\342\200\251'
gs_check "subt-410 a U+2029 in a file importing a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# A folder named like the barrel may be what the bundler picks, so a strict barrel is read beside it, not instead of it.
D="$(subt_rn "import R from './iap';
await R.presentPaywall();")"
printf "export { default } from 'react-native-purchases-ui';\n" > "$D/src/iap.mjs"
mkdir -p "$D/src/iap"; printf "export { default } from '@acme/paywall';\n" > "$D/src/iap/index.ts"
gs_check "subt-411 a folder index beside a strict .mjs barrel re-exporting another paywall is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import R from './iap';
await R.presentPaywall();")"
printf "export { default } from 'react-native-purchases-ui';\n" > "$D/src/iap.mjs"
mkdir -p "$D/src/iap"; printf '{"main":"lib.js"}' > "$D/src/iap/package.json"
printf "export { default } from '@acme/paywall';\n" > "$D/src/iap/lib.js"
gs_check "subt-412 a same-named folder with its own package.json beside a strict .mjs barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_rn "import R from './iap';
await R.presentPaywall();")"
printf "export { default } from 'react-native-purchases-ui';\n" > "$D/src/iap.mjs"
mkdir -p "$D/src/iap"; printf "export { default } from 'react-native-purchases-ui';\n" > "$D/src/iap/index.mjs"
gs_clear "subt-413 a folder index beside a strict .mjs barrel that re-exports the same UI stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
# Checks of the strict scan that each need a fixture of their own.
cap_strict() {  # a Capacitor paywall behind a strict .mjs barrel, plus $1 at $2
  D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
  printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
  [ -z "$2" ] || printf -- "$1" > "$D/$2"
}
cap_strict 'const own = {};\012registerPlugin(\047RevenueCatUI\047, { web: own });\012' src/web.js
gs_check "subt-414 a second registerPlugin of RevenueCatUI beside a strict barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
cap_strict 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012export * from \047@acme/own-ui\047;\012' src/iap.mjs
gs_check "subt-415 a second star export of another package in a strict barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
cap_strict 'import U from \047app/src/iap\047;\012U[pick()] = f;\012' src/patch.js
printf '{"name":"app","dependencies":{"app":"file:.","@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}' > "$D/package.json"
gs_check "subt-416 a declared package path naming a strict barrel file that writes a computed key is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
mkdir -p "$D/src/iap"; printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap/index.mjs"
printf -- 'import U from \047app/src/iap\047;\012U[pick()] = f;\012' > "$D/src/patch.js"
printf '{"name":"app","dependencies":{"app":"file:.","@capacitor/core":"6.0.0","@capacitor/ios":"6.0.0"}}' > "$D/package.json"
gs_check "subt-417 a declared package path naming a strict barrel folder that writes a computed key is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
cap_strict '' ''
mkdir -p "$D/android/app/build"
dd if=/dev/zero of="$D/android/app/build/a.bin" bs=1 count=0 seek=21000000 2>/dev/null
dd if=/dev/zero of="$D/android/app/build/b.bin" bs=1 count=0 seek=21000000 2>/dev/null
gs_check "subt-418 two files under the per-file cap but past the strict byte budget together keep the finding" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
cap_strict '' ''
mkdir -p "$D/android/app/build/many"
(cd "$D/android/app/build/many" && seq 1 20001 | sed 's/^/f/' | xargs touch)
gs_check "subt-419 a tree past the strict file count budget keeps the finding" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
cap_strict 'const m = await import(\047./iap\047);\012wrap(m);\012' src/lazy.js
gs_check "subt-420 a dynamic import of a strict barrel passed on whole is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# A data file, since the source scan already keeps the finding for an unreadable source file.
cap_strict 'data\012' src/locked.dat
chmod 000 "$D/src/locked.dat"
gs_check "subt-421 an unreadable data file beside a strict barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# The paywall file list is filtered by one grep pass. A name with spaces still reaches the barrel check.
D="$(subt_cap "export const policy2 = 1;")"
mkdir -p "$D/src/my mods"
printf -- 'import { RevenueCatUI } from \047../iap\047;\012await RevenueCatUI.presentPaywall();\012' > "$D/src/my mods/pay wall.ts"
printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
gs_clear "subt-422 a paywall file with spaces in its path behind a strict barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_cap "export const policy2 = 1;")"
mkdir -p "$D/src/my mods"
printf -- 'import { RevenueCatUI } from \047../iap\047;\012await RevenueCatUI.presentPaywall();\012' > "$D/src/my mods/pay wall.ts"
printf -- 'export { CustomerCenter as RevenueCatUI } from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
gs_check "subt-423 a paywall file with spaces in its path behind a barrel exporting another object is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
printf -- '[].constructor.constructor(\047globalThis.x = 1\047)();\012' > "$D/src/patch.js"
gs_check "subt-424 a Function reached through constructor.constructor beside a strict barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
printf -- 'export class Store {\012  constructor() { this.name = this.constructor.name; }\012}\012' > "$D/src/store.js"
gs_clear "subt-425 a class constructor beside a strict barrel stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
mkdir -p "$D/src"; printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
mkdir -p "$D/src"; printf -- 'import U from \047./iap\047;\012const k = \047present\047 + \047Paywall\047;\012U[k] = f;\012// \377\012' > "$D/src/patch.js"
gs_check "subt-383 a non-UTF-8 file that imports the barrel and writes a computed key is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
mkdir -p "$D/src"; printf -- 'export * from \047@revenuecat/purchases-capacitor-ui\047;\012' > "$D/src/iap.mjs"
mkdir -p "$D/src"; printf -- '\000\001RevenueCatUI\000\002' > "$D/src/blob.bin"
gs_check "subt-384 a binary file holding RevenueCatUI beside a newly followed barrel is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_flutter "part of 'main.dart';
Widget footer() => PaywallFooterView(offering: null, onDismiss: () {});")"
printf "import 'package:flutter/material.dart';\nimport 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\n" > "$D/lib/main.dart"
gs_clear "subt-286 a Dart PaywallFooterView in a part file stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 0
# 2455 a PaywallFooterView in a Dart part file shares its library's RevenueCat import, like the full paywall.
D="$(subt_flutter "part of 'main.dart';
Widget footer() => PaywallFooterView(contentCreator: (p) => const SizedBox());")"
printf "import 'package:flutter/material.dart';\nimport 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\nvoid main() => runApp(const App());\n" > "$D/lib/main.dart"
gs_clear "2455-8 a PaywallFooterView in a Dart part file stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_flutter "part of 'main.dart';
Widget footer() => PaywallFooterView(contentCreator: (p) => const SizedBox());")"
printf "import 'package:flutter/material.dart';\npart 'paywall.dart';\nvoid main() => runApp(const App());\n" > "$D/lib/main.dart"
gs_check "2455-9 the same part file under a library with no RevenueCat import is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
# A PaywallFooterView in a Dart part file shares its library's RevenueCat import, like the full paywall.
D="$(subt_flutter "part of 'main.dart';
Widget footer() => PaywallFooterView(contentCreator: (p) => const SizedBox());")"
printf "import 'package:flutter/material.dart';\nimport 'package:purchases_ui_flutter/purchases_ui_flutter.dart';\npart 'paywall.dart';\nvoid main() => runApp(const App());\n" > "$D/lib/main.dart"
gs_clear "2455-8 a PaywallFooterView in a Dart part file stays silent" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS'
D="$(subt_flutter "part of 'main.dart';
Widget footer() => PaywallFooterView(contentCreator: (p) => const SizedBox());")"
printf "import 'package:flutter/material.dart';\npart 'paywall.dart';\nvoid main() => runApp(const App());\n" > "$D/lib/main.dart"
gs_check "2455-9 the same part file under a library with no RevenueCat import is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "export const helper = 1;\n" > "$D/src/iap.ts"; mkdir -p "$D/src/iap"; printf '{"name":"iap","main":"entry.js"}\n' > "$D/src/iap/package.json"
printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/iap/entry.js"
gs_check "2455-10 a file next to the folder wins over the folder's main, as in Node, and is flagged" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1
D="$(subt_cap "import { RevenueCatUI } from './iap';
await RevenueCatUI.presentPaywall();")"
printf "export const helper = 1;\n" > "$D/src/iap.ts"; printf "export * from '@revenuecat/purchases-capacitor-ui';\n" > "$D/src/other.mjs"
gs_check "2455-11 a .mjs file the paywall never imports does not clear it" "$D" 'APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS' 1

D="$(mk_android_perm '<application android:debuggable="true"/>')"
gs_check "dbg-1 debuggable true is flagged" "$D" 'ANDROID-DEBUGGABLE-RELEASE' 1
D="$(mk_android_perm '<application android:debuggable="false"/>')"
gs_check "dbg-2 debuggable false stays silent" "$D" 'ANDROID-DEBUGGABLE-RELEASE' 0

D="$(mk_android_perm '<application><service android:name=".S" android:foregroundServiceType="specialUse"/></application>')"
gs_check "fgs-1 specialUse without the subtype property is flagged" "$D" 'ANDROID-FGS-SPECIAL-USE-UNDECLARED' 1
D="$(mk_android_perm '<application><service android:name=".S" android:foregroundServiceType="specialUse"><property android:name="android.app.PROPERTY_SPECIAL_USE_FGS_SUBTYPE" android:value="sync"/></service></application>')"
gs_check "fgs-2 specialUse with the subtype property stays silent" "$D" 'ANDROID-FGS-SPECIAL-USE-UNDECLARED' 0
# A <queries> intent names apps this app wants to see (package visibility). It declares no deep link.
D="$(mk_android_perm '<queries><intent><action android:name="android.intent.action.VIEW"/><data android:scheme="tel"/></intent></queries>')"
gs_check "dlq-1 a scheme inside <queries> is not a deep link" "$D" 'BOTH-UNSAFE-DEEPLINK' 0
D="$(mk_android_perm '<queries>
  <intent>
    <action android:name="android.intent.action.SENDTO" />
    <data android:scheme="mailto" />
  </intent>
</queries>')"
gs_check "dlq-2 a scheme inside a multi-line <queries> is not a deep link" "$D" 'BOTH-UNSAFE-DEEPLINK' 0
D="$(mk_android_perm '<queries><intent><action android:name="android.intent.action.VIEW"/><data android:scheme="tel"/></intent></queries><application><activity android:name=".Main"><intent-filter><action android:name="android.intent.action.VIEW"/><data android:scheme="acme"/></intent-filter></activity></application>')"
gs_check "dlq-3 a custom scheme in an intent-filter next to <queries> is flagged" "$D" 'BOTH-UNSAFE-DEEPLINK' 1
D="$(mk_android_perm '<!-- Optional <queries> for package visibility --><application><activity android:name=".Main"><intent-filter><data android:scheme="acme"/></intent-filter></activity></application>')"
gs_check "dlq-comment a <queries> inside a comment does not hide a deep link" "$D" 'BOTH-UNSAFE-DEEPLINK' 1
D="$(mk_android_perm '')"; rm "$D/android/app/src/main/AndroidManifest.xml"
printf '%s\n' '<manifest><application><activity android:name=".Main"><intent-filter><data android:scheme="acme"/></intent-filter></activity></application></manifest>' > "$D/android/app/src/main/AndroidManifest-release.xml"
gs_check "dlq-renamed a scheme in a renamed manifest is still read" "$D" 'BOTH-UNSAFE-DEEPLINK' 1
D="$(mk_android_perm '<application><activity android:name=".Main"><intent-filter><action android:name="android.intent.action.VIEW"/><data android:scheme="acme"/></intent-filter></activity></application>')"
gs_check "dlq-4 a custom scheme in an intent-filter is flagged" "$D" 'BOTH-UNSAFE-DEEPLINK' 1
D="$(mk_android_perm '
<queries><intent><data android:scheme="tel" /></intent></queries>
<application><activity android:name=".Main"><intent-filter>
<data android:scheme="acme" />
</intent-filter></activity></application>')"
rr_run "$D"
grep -q 'file\. android/app/src/main/AndroidManifest\.xml:4$' <<<"$(grep -A1 'BOTH-UNSAFE-DEEPLINK' <<<"$OUT")" && ok "gs dlq-5 the finding names the intent-filter scheme, not the <queries> one" || bad "gs dlq-5 the finding names the intent-filter scheme, not the <queries> one (rc=$RC)"
rm -rf "$D"

D="$(mk_android_perm '')"; printf "android { compileSdk 36\n defaultConfig { ndk { abiFilters 'armeabi-v7a' } } }\n" > "$D/android/app/build.gradle"
gs_check "abi-1 armeabi-v7a only is flagged" "$D" 'ANDROID-64BIT-ABI-MISSING' 1
D="$(mk_android_perm '')"; printf "android { compileSdk 36\n defaultConfig { ndk { abiFilters 'armeabi-v7a', 'arm64-v8a' } } }\n" > "$D/android/app/build.gradle"
gs_check "abi-2 armeabi-v7a with arm64-v8a stays silent" "$D" 'ANDROID-64BIT-ABI-MISSING' 0
D="$(gs_ios Net.c 'int a = inet_addr("1.2.3.4");')"
gs_check "ipv6-4 a C source is scanned" "$D" 'APPLE-2.5.5-IPV4-ONLY-NETWORKING' 1
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/Config"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 12.0\n' > "$D/Config/Base.xcconfig"
gs_check "ios13-5 an xcconfig 12.0 target is flagged" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 1
# Round 2 attack regressions (gap sweep 2026-11-15).
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/Config"; printf 'IPHONEOS_DEPLOYMENT_TARGET[sdk=iphoneos*] = 12.0\n' > "$D/Config/Base.xcconfig"
gs_check "ios13-6 an sdk-qualified xcconfig 12.0 target is flagged" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 1
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/Config"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 12.0 // minimum\n' > "$D/Config/Base.xcconfig"
gs_check "ios13-7 a commented xcconfig 12.0 target is flagged" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 1
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/ThirdParty/curl"; printf 'int a = inet_addr("1.2.3.4");\n' > "$D/ThirdParty/curl/x.c"
gs_check "ipv6-5 vendored C under ThirdParty stays silent" "$D" 'APPLE-2.5.5-IPV4-ONLY-NETWORKING' 0
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/ThirdParty/curl"; printf '/* signIn via OAuth bearer, createAccount */\nint CRYPTO_THREAD_ID;\n' > "$D/ThirdParty/curl/oauth2.c"
gs_check "vendor-1 vendored C never raises the account deletion finding" "$D" 'NO-ACCOUNT-DELETION' 0
D="$(mk_android_perm "<application android:debuggable='true'/>")"
gs_check "dbg-3 single-quoted debuggable true is flagged" "$D" 'ANDROID-DEBUGGABLE-RELEASE' 1
D="$(mk_android_perm '')"; mkdir -p "$D/android/app/src/debug"; printf '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application android:debuggable="true"/></manifest>' > "$D/android/app/src/debug/AndroidManifest.xml"
gs_check "dbg-4 a debug-only manifest stays silent" "$D" 'ANDROID-DEBUGGABLE-RELEASE' 0
D="$(mk_android_perm '<application><service android:name=".A" android:foregroundServiceType="specialUse"><property android:name="android.app.PROPERTY_SPECIAL_USE_FGS_SUBTYPE" android:value="sync"/></service><service android:name=".B" android:foregroundServiceType="dataSync|specialUse"/></application>')"
gs_check "fgs-3 a second specialUse service without its own property is flagged" "$D" 'ANDROID-FGS-SPECIAL-USE-UNDECLARED' 1
D="$(mk_android_perm '<application><service android:name=".A" tools:foregroundServiceType="specialUse"/></application>')"
gs_check "fgs-4 a tools: override stays silent" "$D" 'ANDROID-FGS-SPECIAL-USE-UNDECLARED' 0
D="$(mk_android_perm '')"; printf "android { compileSdk 36\n buildTypes { debug { ndk { abiFilters 'arm64-v8a' } }\n release { ndk { abiFilters 'armeabi-v7a' } } } }\n" > "$D/android/app/build.gradle"
gs_check "abi-3 a debug arm64 filter never hides a 32-bit only release filter" "$D" 'ANDROID-64BIT-ABI-MISSING' 1
D="$(mk_android_perm '')"; printf 'android { compileSdk = 36\n defaultConfig { ndk { abiFilters += listOf("x86") } } }\n' > "$D/android/app/build.gradle.kts"
gs_check "abi-4 an x86 only Kotlin DSL filter is flagged" "$D" 'ANDROID-64BIT-ABI-MISSING' 1
D="$(mk_android_perm '')"; printf 'android { compileSdk = 36\n defaultConfig { ndk { abiFilters += listOf("x86", "x86_64") } } }\n' > "$D/android/app/build.gradle.kts"
gs_check "abi-5 x86 with x86_64 stays silent" "$D" 'ANDROID-64BIT-ABI-MISSING' 0
# Round 3 attack regressions (gap sweep 2026-11-15).
D="$(mk_android_perm "<application><service android:name='.S' android:foregroundServiceType='specialUse'/></application>")"
gs_check "fgs-5 single-quoted specialUse without a property is flagged" "$D" 'ANDROID-FGS-SPECIAL-USE-UNDECLARED' 1
D="$(mk_android_perm '')"; printf 'android { compileSdk = 36\n defaultConfig { ndk {\n abiFilters += setOf(\n "armeabi-v7a"\n )\n } } }\n' > "$D/android/app/build.gradle.kts"
gs_check "abi-6 a multi-line 32-bit only setOf is flagged" "$D" 'ANDROID-64BIT-ABI-MISSING' 1
D="$(mk_android_perm '')"; printf 'android { compileSdk = 36\n defaultConfig { ndk {\n abiFilters += setOf("armeabi-v7a",\n "arm64-v8a")\n } } }\n' > "$D/android/app/build.gradle.kts"
gs_check "abi-7 a pair split across lines stays silent" "$D" 'ANDROID-64BIT-ABI-MISSING' 0
D="$(mk_android_perm '')"; printf "android { compileSdk 36\n defaultConfig { ndk { abiFilters 'armeabi-v7a' // TODO add 'arm64-v8a'\n } } }\n" > "$D/android/app/build.gradle"
gs_check "abi-8 a comment naming arm64-v8a never hides a 32-bit only filter" "$D" 'ANDROID-64BIT-ABI-MISSING' 1
# Round 4 attack regressions (gap sweep 2026-11-15). Parsed, not pattern matched.
D="$(mk_android_perm '<!-- android.app.PROPERTY_SPECIAL_USE_FGS_SUBTYPE --><application><service android:name=".A" android:foregroundServiceType="specialUse"/></application>')"
gs_check "fgs-6 a property named only in a comment never satisfies the check" "$D" 'ANDROID-FGS-SPECIAL-USE-UNDECLARED' 1
D="$(mk_android_perm '<application><service android:name=".A" android:foregroundServiceType="specialUse"/><service android:name=".B"><property android:name="android.app.PROPERTY_SPECIAL_USE_FGS_SUBTYPE" android:value="x"/></service></application>')"
gs_check "fgs-7 another service's property never satisfies the check" "$D" 'ANDROID-FGS-SPECIAL-USE-UNDECLARED' 1
D="$(mk_android_perm '<application><service android:name=".A" android:foregroundServiceType=
"specialUse"/></application>')"
gs_check "fgs-8 an attribute value on the next line is still read" "$D" 'ANDROID-FGS-SPECIAL-USE-UNDECLARED' 1
D="$(mk_android_perm '')"; printf 'android { compileSdk 36\n defaultConfig { ndk { abiFilters "armeabi-v7a" /* TODO "arm64-v8a" */ } } }\n' > "$D/android/app/build.gradle"
gs_check "abi-9 a block comment naming arm64-v8a never hides a 32-bit only filter" "$D" 'ANDROID-64BIT-ABI-MISSING' 1
D="$(mk_android_perm '')"; printf 'android { compileSdk 36\n defaultConfig { ndk {\n /* abiFilters "armeabi-v7a" */\n abiFilters "arm64-v8a" } } }\n' > "$D/android/app/build.gradle"
gs_check "abi-10 a commented-out filter stays silent" "$D" 'ANDROID-64BIT-ABI-MISSING' 0
D="$(mk_android_perm '')"; printf 'android { compileSdk = 36\n defaultConfig { ndk {\n abiFilters += "armeabi-v7a"\n abiFilters += "arm64-v8a"\n } } }\n' > "$D/android/app/build.gradle.kts"
gs_check "abi-11 consecutive += statements in one block are merged" "$D" 'ANDROID-64BIT-ABI-MISSING' 0
# Round 5 attack regression. getByName blocks keep their own scope.
D="$(mk_android_perm '')"; printf "android { compileSdk 36\n buildTypes {\n getByName('release') { ndk { abiFilters 'armeabi-v7a' } }\n getByName('benchmark') { ndk { abiFilters 'arm64-v8a' } }\n } }\n" > "$D/android/app/build.gradle"
gs_check "abi-12 another build type's 64-bit ABI never hides release" "$D" 'ANDROID-64BIT-ABI-MISSING' 1
# Round 6 attack regression. abiFilters -= removes an ABI.
D="$(mk_android_perm '')"; printf 'android { compileSdk = 36\n defaultConfig { ndk {\n abiFilters += "armeabi-v7a"\n abiFilters += "arm64-v8a"\n abiFilters -= "arm64-v8a"\n } } }\n' > "$D/android/app/build.gradle.kts"
gs_check "abi-13 a removed 64-bit ABI no longer counts" "$D" 'ANDROID-64BIT-ABI-MISSING' 1
# Round 7 attack regression. a framework target below 13 beside an iOS 17 app stays silent.
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/App.xcodeproj"
printf '{\n\t\tA1 = {\n\t\t\tisa = XCBuildConfiguration;\n\t\t\tbuildSettings = {\n\t\t\t\tIPHONEOS_DEPLOYMENT_TARGET = 17.0;\n\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = com.x.app;\n\t\t\t};\n\t\t};\n\t\tF1 = {\n\t\t\tisa = XCBuildConfiguration;\n\t\t\tbuildSettings = {\n\t\t\t\tIPHONEOS_DEPLOYMENT_TARGET = 12.0;\n\t\t\t\tPRODUCT_NAME = Fw;\n\t\t\t\tSKIP_INSTALL = YES;\n\t\t\t};\n\t\t};\n}\n' > "$D/App.xcodeproj/project.pbxproj"
gs_check "ios13-8 a framework target below 13 beside an iOS 17 app stays silent" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 0
# Round 8 attack regression. abiFilters.remove() and .clear() remove ABIs.
D="$(mk_android_perm '')"; printf 'android { compileSdk = 36\n defaultConfig { ndk {\n abiFilters += setOf("armeabi-v7a", "arm64-v8a")\n abiFilters.remove("arm64-v8a")\n } } }\n' > "$D/android/app/build.gradle.kts"
gs_check "abi-14 abiFilters.remove of the 64-bit ABI is flagged" "$D" 'ANDROID-64BIT-ABI-MISSING' 1
D="$(mk_android_perm '')"; printf 'android { compileSdk = 36\n defaultConfig { ndk {\n abiFilters += setOf("arm64-v8a")\n abiFilters.clear()\n abiFilters += "armeabi-v7a"\n } } }\n' > "$D/android/app/build.gradle.kts"
gs_check "abi-15 abiFilters.clear drops earlier ABIs" "$D" 'ANDROID-64BIT-ABI-MISSING' 1
# ANDROID-ADVERTISING-ID false positives. tools:node="remove" strips the AD_ID permission that an SDK such as
# firebase-analytics merges in, and AD_ID at the end of a longer word (THREAD_ID) is not the advertising ID.
AD_PERM='android:name="com.google.android.gms.permission.AD_ID"'
D="$(mk_android_perm "<uses-permission $AD_PERM tools:node=\"remove\"/>")"
gs_check "adid-1 a removed AD_ID permission stays silent" "$D" 'ANDROID-ADVERTISING-ID' 0
D="$(mk_android_perm "<uses-permission $AD_PERM tools:node=\"remove\" tools:selector=\"com.example.library1\"/>")"
gs_check "adid-sel a removal scoped to one library still counts" "$D" 'ANDROID-ADVERTISING-ID' 1
D="$(mk_android_perm "<uses-permission
    $AD_PERM
    tools:node=\"remove\" />")"
gs_check "adid-2 a removed AD_ID permission split across lines stays silent" "$D" 'ANDROID-ADVERTISING-ID' 0
D="$(mk_android_perm '')"; printf '{ "Values": { "TELEGRAM_THREAD_ID": "" } }\n' > "$D/local.settings.json"
gs_check "adid-3 THREAD_ID in a config file stays silent" "$D" 'ANDROID-ADVERTISING-ID' 0
D="$(mk_android_perm "<uses-permission $AD_PERM/>")"
gs_check "adid-4 a declared AD_ID permission is flagged" "$D" 'ANDROID-ADVERTISING-ID' 1
D="$(mk_android_perm '<uses-permission android:name="android.permission.ACCESS_ADSERVICES_AD_ID"/>')"
gs_check "adid-5 a declared ACCESS_ADSERVICES_AD_ID permission is flagged" "$D" 'ANDROID-ADVERTISING-ID' 1
D="$(mk_android_perm "<uses-permission $AD_PERM tools:node=\"remove\"/>")"; mkdir -p "$D/android/app/src/main/java"
printf 'val info = AdvertisingIdClient.getAdvertisingIdInfo(context)\n' > "$D/android/app/src/main/java/Ads.kt"
rr_run "$D"
grep -q '^      file\. android/app/src/main/java/Ads\.kt:1$' <<<"$(grep -A1 'ANDROID-ADVERTISING-ID' <<<"$OUT")" && ok "gs adid-6 a removed permission never hides a getAdvertisingIdInfo call, and the finding names the call" || bad "gs adid-6 a removed permission never hides a getAdvertisingIdInfo call, and the finding names the call"
rm -rf "$D"
# The other Play permission checks read a removed permission the same way.
D="$(mk_android_perm '<uses-permission android:name="android.permission.ACCESS_BACKGROUND_LOCATION" tools:node="remove"/>')"
gs_check "perm-1 a removed background location permission stays silent" "$D" 'GOOGLE-PERM-BACKGROUND-LOCATION' 0
D="$(mk_android_perm '<uses-permission android:name="android.permission.ACCESS_BACKGROUND_LOCATION"/>')"
gs_check "perm-2 a declared background location permission is flagged" "$D" 'GOOGLE-PERM-BACKGROUND-LOCATION' 1
D="$(mk_android_perm '<uses-permission android:name="android.permission.READ_CALL_LOG" tools:node="remove"/>')"
gs_check "perm-3 a removed call log permission stays silent" "$D" 'GOOGLE-PERM-SMS-CALLLOG' 0
D="$(mk_android_perm '<uses-permission android:name="android.permission.READ_CALL_LOG" tools:node="remove"/>')"
gs_check "perm-4 a removed call log permission needs no disclosure" "$D" 'ANDROID-USER-DATA-DISCLOSURE' 0
D="$(mk_android_perm '<uses-permission android:name="android.permission.READ_CALL_LOG"/>')"
gs_check "perm-5 a declared call log permission is flagged" "$D" 'GOOGLE-PERM-SMS-CALLLOG' 1
D="$(mk_android_perm '<uses-permission android:name="android.permission.MANAGE_EXTERNAL_STORAGE" tools:node="remove"/>')"
gs_check "perm-6 a removed all files permission stays silent" "$D" 'GOOGLE-PERM-ALL-FILES' 0
# X feedback, November 2026. a pre-permission button titled Allow, per Apple HIG Privacy.
# Clean fixtures, so a pass means exit 0, CLEAR, and the finding at MEDIUM or absent.
PP_KEYS='<key>NSLocationWhenInUseUsageDescription</key><string>Shows the nearest mosque on the map.</string><key>NSCameraUsageDescription</key><string>Scans a QR code to join a group.</string>'
pp_case() {  # $1 label, $2 file name in App, $3 content, $4 expect the finding (1) or not (0)
  local d has=0 sev=1; d="$(mk_rr_ios "$PP_KEYS" 'let ready = true')"; printf '%s\n' "$3" > "$d/App/$2"; rr_run "$d"
  rr_has 'APPLE-5.1.1-PRE-PROMPT-ALLOW-BUTTON' && has=1
  [ "$has" = "1" ] && ! rr_has '\[MEDIUM\][[:space:]]*APPLE-5.1.1-PRE-PROMPT-ALLOW-BUTTON' && sev=0
  if [ "$RC" -eq 0 ] && rr_has '^CLEAR\.' && [ "$has" = "$4" ] && [ "$sev" = "1" ]; then ok "$1"; else bad "$1 (rc=$RC has=$has)"; fi
  rm -rf "$d"
}
pp_case "pp-1 an Allow button beside a permission request is flagged" Pre.swift 'import SwiftUI
struct P: View { var body: some View { Button("Allow Location") { CLLocationManager().requestWhenInUseAuthorization() } } }' 1
pp_case "pp-2 a Continue button stays silent" Pre.swift 'import SwiftUI
struct P: View { var body: some View { Button("Continue") { CLLocationManager().requestWhenInUseAuthorization() } } }' 0
pp_case "pp-3 an Allow button with no permission request in the file stays silent" Pre.swift 'Button("Allow Location") { }' 0
pp_case "pp-4 the same Allow button in a Kotlin file never raises the Apple rule" Pre.kt 'Button("Allow") { CLLocationManager().requestWhenInUseAuthorization() }' 0
pp_case "pp-5 a Settings toggle labelled Allow stays silent" Settings.swift 'import SwiftUI
struct S: View { @State var on = false
var body: some View { Toggle(isOn: $on) { Text("Allow notifications") } } }
func ask() { CLLocationManager().requestWhenInUseAuthorization() }' 0
pp_case "pp-6 an Allow button inside a comment stays silent" Pre.swift '// Button("Allow") { manager.requestWhenInUseAuthorization() }
let x = 1' 0
pp_case "pp-7 an iOS-shaped Allow button in an .android.tsx file stays silent" Screen.android.tsx '<Button title="Allow" onPress={() => request(PERMISSIONS.IOS.CAMERA)} />' 0
pp_case "pp-8 the same React Native button in a shared file is flagged" Screen.tsx '<Button title="Allow" onPress={() => request(PERMISSIONS.IOS.CAMERA)} />' 1
pp_case "pp-9 an Objective-C Allow title beside requestAccessForMediaType is flagged" Pre.m '[button setTitle:@"Allow" forState:UIControlStateNormal];
[AVCaptureDevice requestAccessForMediaType:AVMediaTypeVideo completionHandler:^(BOOL g){}];' 1
pp_case "pp-10 a generic api.request() is not a permission request" Net.swift 'let b = Button("Allow") { api.request() }' 0
pp_case "pp-11 a commented-out permission request stays silent" Pre.swift 'Button("Allow downloads") { allowDownloads = true }
// manager.requestWhenInUseAuthorization()' 0
pp_case "pp-12 a button and request inside a block comment stay silent" Pre.swift '/*
Button("Allow") { manager.requestWhenInUseAuthorization() }
*/
let z = 2' 0
pp_case "pp-13 a trailing comment on a code line stays silent" Pre.swift 'let y = 1 // Button("Allow") { m.requestWhenInUseAuthorization() }' 0
pp_case "pp-15 a URL string before the button does not hide it" Pre.swift 'let u = "https://x.io/a"; Button("Allow") { m.requestWhenInUseAuthorization() }' 1

pp_case "pp-16 a button inside a nested Swift comment stays silent" Pre.swift '/* outer
   /* nested */
   Button("Allow") { m.requestWhenInUseAuthorization() }
*/
let k = 1' 0
pp_case "pp-17 a comment marker inside a multiline string does not hide the button" Pre.swift 'let explanation = """
Show /* to describe a wildcard.
"""
Button("Allow") { m.requestWhenInUseAuthorization() }' 1
pp_case "pp-18 an Allow text outside the button closure stays silent" Pre.swift 'Button(action: { m.requestWhenInUseAuthorization() }) {
    Text("Continue")
}
Text("Allow Location")' 0
pp_case "pp-20 an Objective-C title with a space after the colon is flagged" Pre.m '[button setTitle: @"Allow" forState:UIControlStateNormal];
[AVCaptureDevice requestAccessForMediaType:AVMediaTypeVideo
                       completionHandler:^(BOOL g){}];' 1
pp_case "pp-22 a Swift raw string with a quote and comment marker does not hide the button" Pre.swift 'let e = #"a quote " and /* literal text"#
Button("Allow") { manager.requestWhenInUseAuthorization() }' 1
pp_case "pp-23 a JS template literal spanning lines does not hide the button" Screen.tsx 'const t = `line one
line two /* not a comment`;
export const S = () => <Button title="Allow" onPress={() => request(PERMISSIONS.IOS.CAMERA)} />' 1
BIG="$(printf 'Button("Allow") { m.requestWhenInUseAuthorization() }\n'; seq 1 100000 | sed 's/^/let v/;s/$/ = 1/')"
pp_case "pp-21 a match early in a very large file is not lost" Big.swift "$BIG" 1

# Every report names its rule pack and the range of source dates, so a stale checklist is visible.
D="$(gs_ios ok.swift 'let a = 1')"; rr_run "$D"
rr_has 'Rule pack. v[0-9]' && rr_has 'dated sources were verified between' && [ "$RC" -eq 0 ] && ok "rp-1 the report names its rule pack and date range" || bad "rp-1 the report names its rule pack and date range (rc=$RC)"
rp_pack() {  # $1 JSON for the deadlines file. sets SP to a copied guard that reads it
  SP="$(mktemp -d)"; mkdir -p "$SP/agent-os/hooks" "$SP/data"; cp "$HERE/app-store-compliance-guard.sh" "$SP/agent-os/hooks/"
  printf '9.9.9\n' > "$SP/VERSION"; printf '%s\n' "$1" > "$SP/data/regulatory-deadlines.json"
}
rp_run() { OUT="$(env "$@" bash "$SP/agent-os/hooks/app-store-compliance-guard.sh" "$D" 2>&1)"; RC=$?; }
OLD61="$(python3 -c 'import datetime; print(datetime.date.today() - datetime.timedelta(days=61))')"
rp_pack "{\"deadlines\":[{\"verified_on\": \"$OLD61\"}]}"; rp_run APP_STORE_GUARD_STALE_DAYS=abc
rr_has 'Rule pack STALE. Older than 60 days' && [ "$RC" -eq 0 ] && ok "rp-2 a non-numeric window falls back to 60 days" || bad "rp-2 a non-numeric window falls back to 60 days (rc=$RC)"
rm -rf "$SP"; rp_pack '{"deadlines":[{"verified_on": "2020-01-01"}]}'; rp_run X=1
rr_has 'v9.9.9. Its 1 dated sources were verified between 2020-01-01 and 2020-01-01' && rr_has 'Rule pack STALE' && [ "$RC" -eq 0 ] && ok "rp-3 an old rule pack is marked stale" || bad "rp-3 an old rule pack is marked stale (rc=$RC)"
rm -rf "$SP"; rp_pack '{"deadlines":[{"verified_on": "not-a-date"}]}'; rp_run X=1
rr_has 'Rule pack freshness not checked' && [ "$RC" -eq 0 ] && ok "rp-4 an unreadable date says freshness was not checked" || bad "rp-4 an unreadable date says freshness was not checked (rc=$RC)"
rm -rf "$SP"; rp_pack "{\"deadlines\":[{\"verified_on\": \"$(date +%Y-%m-%d)\"},{\"verified_on\": \"2020-01-01\"}]}"; rp_run X=1
rr_has '1 of 2 dated sources were last verified more than 60 days ago' && ! rr_has 'Rule pack STALE' && [ "$RC" -eq 0 ] && ok "rp-5 one fresh source cannot hide an old one" || bad "rp-5 one fresh source cannot hide an old one (rc=$RC)"
rm -rf "$SP"

SHIM="$(mktemp -d)"; printf '#!/bin/sh\ncase "$1" in -v*|-d) exit 1 ;; esac\nexec /bin/date "$@"\n' > "$SHIM/date"; chmod +x "$SHIM/date"
OUT="$(PATH="$SHIM:$PATH" bash "$GUARD" "$D" 2>&1)"; RC=$?
rr_has 'Rule pack freshness not checked' && ! rr_has 'days ago' && [ "$RC" -eq 0 ] && ok "rp-6 a failing date step reads as not checked, never as a number" || bad "rp-6 a failing date step reads as not checked, never as a number (rc=$RC)"
rm -rf "$SHIM"

# Manual readiness. what a scan cannot prove, recorded by the team.
TODAY="$(date +%Y-%m-%d)"; TOMORROW="$(python3 -c 'import datetime; print(datetime.date.today() + datetime.timedelta(days=1))')"
ALLPASS='"demo_account":"pass","live_backend":"pass","review_notes":"pass","screenshots_match_build":"pass","account_deletion_device_test":"pass","privacy_labels_match_runtime":"pass","iap_reachable_by_reviewer":"pass"'
rd_case() {  # $1 label, $2 json, $3 env assignment or "", $4 expected rc, $5 grep that must match, $6 grep that must not match
  printf '%s' "$2" > "$D/.app-review-readiness.json"
  if [ -n "$3" ]; then OUT="$(env "$3" bash "$GUARD" "$D" 2>&1)"; RC=$?; else rr_run "$D"; fi
  if [ "$RC" -eq "$4" ] && { [ -z "$5" ] || rr_has "$5"; } && { [ -z "$6" ] || ! rr_has "$6"; }; then ok "$1"; else bad "$1 (rc=$RC)"; fi
}
rm -f "$D/.app-review-readiness.json"; rr_run "$D"
rr_has 'Manual checks for this project. Not attested' && rr_has 'an in-app purchase the reviewer can reach' && [ "$RC" -eq 0 ] && ok "rd-1 no readiness file is named but does not block" || bad "rd-1 no readiness file is named but does not block (rc=$RC)"
OUT="$(APP_STORE_GUARD_REQUIRE_READINESS=1 bash "$GUARD" "$D" 2>&1)"; RC=$?
rr_has 'MANUAL-READINESS-MISSING' && [ "$RC" -eq 2 ] && ok "rd-2 required readiness with no file blocks" || bad "rd-2 required readiness with no file blocks (rc=$RC)"
rd_case "rd-3 a failed demo account blocks" "{\"checked_on\":\"$TODAY\",\"checks\":{\"demo_account\":\"fail\"}}" "" 2 'MANUAL-DEMO-ACCOUNT-FAILED' ''
rd_case "rd-4 open items without enforce only inform" "{\"checked_on\":\"$TODAY\",\"checks\":{\"demo_account\":\"pass\"}}" "" 0 'Still open' 'UNVERIFIED'
rd_case "rd-5 enforce turns an open item into a block" "{\"enforce\":true,\"checked_on\":\"$TODAY\",\"checks\":{\"demo_account\":\"pass\"}}" "" 2 'MANUAL-LIVE-BACKEND-UNVERIFIED' ''
rd_case "rd-6 a readiness file that cannot be read blocks, since a fail inside it cannot be seen" '{"checks": [1,2' "" 2 'MANUAL-READINESS-UNREADABLE' ''
rd_case "rd-7 an old attestation is flagged stale" "{\"checked_on\":\"2020-01-01\",\"checks\":{$ALLPASS}}" "" 0 '7 of 7 attested' ''
rr_has 'MANUAL-READINESS-STALE' && ok "rd-7b the stale attestation names itself" || bad "rd-7b the stale attestation names itself"
rd_case "rd-8 required readiness with an empty checks list blocks" '{"checks":[]}' "APP_STORE_GUARD_REQUIRE_READINESS=1" 2 'MANUAL-READINESS-UNREADABLE' ''
rd_case "rd-9 enforce in a broken file still blocks" '{"enforce":true,"checks":[]}' "" 2 'MANUAL-READINESS-UNREADABLE' ''
J="$(python3 -c 'import json,sys; print(json.dumps({"enforce": True, "checked_on": sys.argv[1], "checks": {"demo_account": chr(0xd800), "live_backend": "fail"}}))' "$TODAY")"
rd_case "rd-10 a lone surrogate never hides a recorded failure" "$J" "" 2 'MANUAL-LIVE-BACKEND-FAILED' ''
J="$(python3 -c 'import json,sys; nl=chr(10); c={k: "pass" for k in sys.argv[1].split(",")}; print(json.dumps({"build": "ok"+nl+"critical"+nl, "checked_on": "2026-11-21"+nl+"critical|MANUAL-INJECTED|x|y", "checks": c}))' "demo_account,live_backend,review_notes,screenshots_match_build,account_deletion_device_test,privacy_labels_match_runtime,iap_reachable_by_reviewer")"
rd_case "rd-11 newlines in build or checked_on never forge a finding" "$J" "" 0 '7 of 7 attested' 'MANUAL-INJECTED'
rr_has '^  \[CRITICAL\]' && bad "rd-11b no critical line appears" || ok "rd-11b no critical line appears"
NA_PRIV="${ALLPASS/\"privacy_labels_match_runtime\":\"pass\"/\"privacy_labels_match_runtime\":\"n/a\"}"
rd_case "rd-12 enforce rejects n/a on privacy even with a reason" "{\"enforce\":true,\"checked_on\":\"$TODAY\",\"notes\":{\"privacy_labels_match_runtime\":\"we collect nothing\"},\"checks\":{$NA_PRIV}}" "" 2 'MANUAL-PRIVACY-LABELS-MATCH-RUNTIME-UNVERIFIED' 'MANUAL-DEMO-ACCOUNT-UNVERIFIED'
rd_case "rd-12b n/a without a reason is not accepted" "{\"enforce\":true,\"checked_on\":\"$TODAY\",\"checks\":{\"demo_account\":\"n/a\"}}" "" 2 'MANUAL-DEMO-ACCOUNT-UNVERIFIED' ''
NA_IAP="${ALLPASS/\"iap_reachable_by_reviewer\":\"pass\"/\"iap_reachable_by_reviewer\":\"n/a\"}"
rd_case "rd-13 n/a with a reason in notes is accepted" "{\"enforce\":true,\"checked_on\":\"$TODAY\",\"notes\":{\"iap_reachable_by_reviewer\":\"no in-app purchases\"},\"checks\":{$NA_IAP}}" "" 0 '7 of 7 attested' 'UNVERIFIED'
rd_case "rd-14 a far future checked_on is flagged" "{\"checked_on\":\"2099-01-01\",\"checks\":{$ALLPASS}}" "" 0 'date in the future' ''
rd_case "rd-14b tomorrow counts as the future" "{\"checked_on\":\"$TOMORROW\",\"checks\":{$ALLPASS}}" "" 0 'date in the future' ''
BS="$(printf '\134')"
rd_case "rd-17 an escaped enforce key still enforces" "{\"en${BS}u0066orce\":true,\"checked_on\":\"$TODAY\",\"checks\":{}}" "" 2 'MANUAL-DEMO-ACCOUNT-UNVERIFIED' ''
rd_case "rd-18 enforce inside notes does not enforce" "{\"checked_on\":\"$TODAY\",\"checks\":{},\"notes\":{\"enforce\":true}}" "" 0 '0 of 7 attested' 'UNVERIFIED'
rd_case "rd-19 malformed notes never hide a recorded failure" "{\"checked_on\":\"$TODAY\",\"checks\":{\"demo_account\":\"fail\"},\"notes\":[1]}" "" 2 'MANUAL-DEMO-ACCOUNT-FAILED' ''
rr_has 'MANUAL-READINESS-NOTES-INVALID' && ok "rd-19b the malformed notes are named" || bad "rd-19b the malformed notes are named"
rd_case "rd-21 a checks list instead of an object blocks" '{"checks":[],"notes":{"enforce":true}}' "" 2 'MANUAL-READINESS-UNREADABLE' ''
rd_case "rd-22 bad checks with an escaped top-level enforce blocks" "{\"en${BS}u0066orce\":true,\"checks\":[]}" "" 2 'MANUAL-READINESS-UNREADABLE' ''
rd_case "rd-27 a repeated key never hides a recorded fail" "{\"checked_on\":\"$TODAY\",\"checks\":{\"demo_account\":\"fail\",\"demo_account\":\"pass\"}}" "" 2 'MANUAL-DEMO-ACCOUNT-FAILED' ''
rr_has 'MANUAL-READINESS-DUPLICATE-KEY' && ok "rd-27b the repeated key is named" || bad "rd-27b the repeated key is named"
rd_case "rd-28 a repeated checks object keeps the first object's fail" "{\"checked_on\":\"$TODAY\",\"checks\":{\"demo_account\":\"fail\"},\"checks\":{\"demo_account\":\"pass\"}}" "" 2 'MANUAL-DEMO-ACCOUNT-FAILED' ''
rd_case "rd-29 repeats at both levels keep a recorded fail" "{\"checked_on\":\"$TODAY\",\"checks\":{\"demo_account\":\"fail\",\"demo_account\":\"pass\"},\"checks\":{\"demo_account\":\"pass\"}}" "" 2 'MANUAL-DEMO-ACCOUNT-FAILED' ''
rd_case "rd-30 a malformed repeated checks entry keeps the valid fail" "{\"checked_on\":\"$TODAY\",\"checks\":{\"demo_account\":\"fail\"},\"checks\":[]}" "" 2 'MANUAL-DEMO-ACCOUNT-FAILED' ''
rr_has 'MANUAL-READINESS-UNREADABLE' && ok "rd-30b the malformed entry is named" || bad "rd-30b the malformed entry is named"
rd_case "rd-31 a trailing comma never hides a recorded fail" '{"checks":{"demo_account":"fail"},}' "" 2 'MANUAL-READINESS-UNREADABLE' ''
rd_case "rd-32 a fail wrapped in a list blocks" "{\"checked_on\":\"$TODAY\",\"checks\":{\"demo_account\":[\"fail\"],\"demo_account\":\"pass\"}}" "" 2 'MANUAL-DEMO-ACCOUNT-INVALID' ''
rd_case "rd-33 a checks list repeated with an object blocks" "{\"checked_on\":\"$TODAY\",\"checks\":[{\"demo_account\":\"fail\"}],\"checks\":{\"demo_account\":\"pass\"}}" "" 2 'MANUAL-READINESS-UNREADABLE' ''
python3 -c 'import sys; open(sys.argv[1], "wb").write(("{\"checked_on\":\"%s\",\"checks\":{\"demo_account\":\"fail\"}}" % sys.argv[2]).encode("utf-16"))' "$D/.app-review-readiness.json" "$TODAY"
rr_run "$D"
rr_has 'MANUAL-DEMO-ACCOUNT-FAILED' && [ "$RC" -eq 2 ] && ok "rd-34 a UTF-16 file is read and its fail blocks" || bad "rd-34 a UTF-16 file is read and its fail blocks (rc=$RC)"
python3 -c 'import sys; n = 600; open(sys.argv[1], "w").write("{\"checks\":{\"demo_account\":\"fail\"},\"build\":" + "{\"x\":" * n + "0" + ",\"x\":0}" * n + "}")' "$D/.app-review-readiness.json"
rr_run "$D"
[ "$RC" -eq 2 ] && rr_has '\[CRITICAL\][[:space:]]*MANUAL-' && ok "rd-35 a deeply nested build value never hides a recorded fail" || bad "rd-35 a deeply nested build value never hides a recorded fail (rc=$RC)"
rm -f "$D/.app-review-readiness.json"; mkdir "$D/.app-review-readiness.json"; rr_run "$D"; rmdir "$D/.app-review-readiness.json"
rr_has 'MANUAL-READINESS-UNREADABLE' && [ "$RC" -eq 2 ] && ok "rd-36 a folder named like the readiness file blocks, never reads as absent" || bad "rd-36 a folder named like the readiness file blocks, never reads as absent (rc=$RC)"
ln -s missing-target.json "$D/.app-review-readiness.json"; rr_run "$D"; rm -f "$D/.app-review-readiness.json"
rr_has 'MANUAL-READINESS-UNREADABLE' && [ "$RC" -eq 2 ] && ok "rd-37 a broken symlink named like the readiness file blocks" || bad "rd-37 a broken symlink named like the readiness file blocks (rc=$RC)"
python3 -c 'import sys; open(sys.argv[1], "wb").write(b"{\"checks\":{\"demo_account\":\"fail\"}," + b"\"x\":0," * 200000 + b"\"x\":0}")' "$D/.app-review-readiness.json"
TO="$(command -v timeout || command -v gtimeout || true)"; T0=$SECONDS
if [ -n "$TO" ]; then OUT="$("$TO" 45 bash "$GUARD" "$D" 2>&1)"; RC=$?; else rr_run "$D"; fi
rr_has 'MANUAL-DEMO-ACCOUNT-FAILED' && [ "$RC" -eq 2 ] && [ $((SECONDS - T0)) -lt 45 ] && ok "rd-38 200000 repeated keys still block quickly" || bad "rd-38 200000 repeated keys still block quickly (rc=$RC, $((SECONDS - T0))s)"
rm -f "$D/.app-review-readiness.json"
printf '{"checked_on":"%s","checks":{"demo_account":"fail"}}' "$TODAY" > "$D/.app-review-readiness.json"
PYSHIM="$(mktemp -d)"; REAL_PY="$(command -v python3)"
printf '#!/bin/sh\nif [ "$1" = "-" ] && [ "${2:-}" = "%s" ]; then mv "$2" "$2.saved"; mkfifo "$2"; fi\nexec "%s" "$@"\n' "$D/.app-review-readiness.json" "$REAL_PY" > "$PYSHIM/python3"; chmod +x "$PYSHIM/python3"
TO="$(command -v timeout || command -v gtimeout || true)"
if [ -n "$TO" ]; then OUT="$(PATH="$PYSHIM:$PATH" "$TO" 30 bash "$GUARD" "$D" 2>&1)"; RC=$?; else OUT="$(PATH="$PYSHIM:$PATH" bash "$GUARD" "$D" 2>&1)"; RC=$?; fi
rr_has 'MANUAL-READINESS-UNREADABLE' && [ "$RC" -eq 2 ] && ok "rd-39 a readiness file swapped for a FIFO before the read blocks, never hangs" || bad "rd-39 a readiness file swapped for a FIFO before the read blocks, never hangs (rc=$RC)"
rm -rf "$PYSHIM" "$D/.app-review-readiness.json" "$D/.app-review-readiness.json.saved"
python3 -c 'import sys; open(sys.argv[1], "wb").write(b"{\"checks\":{\"demo_account\":\"fail\"},\"pad\":\"" + b"x" * (9 * 1024 * 1024) + b"\"}")' "$D/.app-review-readiness.json"
rr_run "$D"
rr_has 'larger than 8 MiB' && [ "$RC" -eq 2 ] && ok "rd-40 a readiness file over 8 MiB blocks without being parsed" || bad "rd-40 a readiness file over 8 MiB blocks without being parsed (rc=$RC)"
printf '{"checked_on":"%s","checks":{"demo_account":"fail"}}' "$TODAY" > "$D/.app-review-readiness.json"
STALL="$(mktemp -d)"
printf 'import os, time\n_o = os.open\ndef _slow(p, *a, **k):\n    if str(p).endswith(".app-review-readiness.json"):\n        time.sleep(60)\n    return _o(p, *a, **k)\nos.open = _slow\n' > "$STALL/sitecustomize.py"
TO="$(command -v timeout || command -v gtimeout || true)"; T0=$SECONDS
if [ -n "$TO" ]; then OUT="$(PYTHONPATH="$STALL" "$TO" 40 bash "$GUARD" "$D" 2>&1)"; RC=$?; else OUT="$(PYTHONPATH="$STALL" bash "$GUARD" "$D" 2>&1)"; RC=$?; fi
rr_has 'could not be read within 10 seconds' && [ "$RC" -eq 2 ] && [ $((SECONDS - T0)) -lt 40 ] && ok "rd-41 a stalled read ends in a block within its deadline" || bad "rd-41 a stalled read ends in a block within its deadline (rc=$RC, $((SECONDS - T0))s)"
rm -rf "$STALL" "$D/.app-review-readiness.json"
printf '{"checked_on":"%s","checks":{"demo_account":"fail"}}' "$TODAY" > "$D/.app-review-readiness.json"
STALL="$(mktemp -d)"
printf 'import os, signal, time\ndel signal.SIGALRM\n_o = os.open\ndef _slow(p, *a, **k):\n    if str(p).endswith(".app-review-readiness.json"):\n        time.sleep(60)\n    return _o(p, *a, **k)\nos.open = _slow\n' > "$STALL/sitecustomize.py"
TO="$(command -v timeout || command -v gtimeout || true)"; T0=$SECONDS
if [ -n "$TO" ]; then OUT="$(PYTHONPATH="$STALL" "$TO" 40 bash "$GUARD" "$D" 2>&1)"; RC=$?; else OUT="$(PYTHONPATH="$STALL" bash "$GUARD" "$D" 2>&1)"; RC=$?; fi
rr_has 'could not be read within 10 seconds' && [ "$RC" -eq 2 ] && [ $((SECONDS - T0)) -lt 40 ] && ok "rd-42 without SIGALRM a stalled read still blocks within its deadline" || bad "rd-42 without SIGALRM a stalled read still blocks within its deadline (rc=$RC, $((SECONDS - T0))s)"
rm -rf "$STALL" "$D/.app-review-readiness.json"
printf '{"checked_on":"%s","checks":{%s}}' "$TODAY" "$ALLPASS" > "$D/.app-review-readiness.json"
SLOWEXIT="$(mktemp -d)"
printf 'import atexit, signal, time\ndel signal.SIGALRM\natexit.register(time.sleep, 12)\n' > "$SLOWEXIT/sitecustomize.py"
OUT="$(PYTHONPATH="$SLOWEXIT" bash "$GUARD" "$D" 2>&1)"; RC=$?
rr_has '7 of 7 attested' && ! rr_has 'within 10 seconds' && [ "$RC" -eq 0 ] && ok "rd-43 a slow exit after a clean read never reports a false timeout" || bad "rd-43 a slow exit after a clean read never reports a false timeout (rc=$RC)"
rm -rf "$SLOWEXIT" "$D/.app-review-readiness.json"
printf '{"checked_on":"%s","checks":{"demo_account":"fail"}}' "$TODAY" > "$D/.app-review-readiness.json"
WD="$(mktemp -d)"
printf 'import os, signal, time\ndel signal.SIGALRM\n_o = os.open\ndef _slow(p, *a, **k):\n    if str(p).endswith(".app-review-readiness.json"):\n        time.sleep(12)\n    return _o(p, *a, **k)\nos.open = _slow\n' > "$WD/sitecustomize.py"
python3 -c 'import sys
src = open(sys.argv[1], encoding="utf-8").read()
start = src.index("<<'"'"'PYR'"'"'\n") + len("<<'"'"'PYR'"'"'\n")
open(sys.argv[2], "w", encoding="utf-8").write(src[start:src.index("\nPYR\n", start)])' "$GUARD" "$WD/reader.py"
python3 -c 'import os, subprocess, sys, time
env = dict(os.environ, PYTHONPATH=sys.argv[2])
child = subprocess.Popen([sys.executable, sys.argv[1], sys.argv[3], "0", ""], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
child.stdout.close()
try:
    child.wait(timeout=25)
except subprocess.TimeoutExpired:
    child.kill()
    sys.exit(1)' "$WD/reader.py" "$WD" "$D/.app-review-readiness.json"
[ $? -eq 0 ] && ok "rd-44 a watchdog whose output pipe is closed still ends the reader" || bad "rd-44 a watchdog whose output pipe is closed still ends the reader"
rm -rf "$WD" "$D/.app-review-readiness.json"
rm -rf "$D"

# Readiness is read per app in a monorepo, with the workspace file as the fallback.
M="$(mk_expo_mono)"; rm -f "$M/apps/app/ios/App/A.swift"
printf '{"checked_on":"%s","checks":{%s}}' "$TODAY" "$ALLPASS" > "$M/apps/app/.app-review-readiness.json"
printf '{"checked_on":"%s","checks":{"demo_account":"fail"}}' "$TODAY" > "$M/apps/kiosk/.app-review-readiness.json"
OUT="$(bash "$GUARD" "$M" 2>&1)"; RC=$?
rr_has 'MANUAL-DEMO-ACCOUNT-FAILED.*apps/kiosk' && rr_has 'Manual checks for apps/app. 7 of 7' && [ "$RC" -eq 2 ] && ok "rd-15 a failure recorded for one app in a monorepo blocks and names it" || bad "rd-15 a failure recorded for one app in a monorepo blocks and names it (rc=$RC)"
rm -f "$M/apps/kiosk/.app-review-readiness.json"; printf '{"checked_on":"%s","checks":{%s}}' "$TODAY" "$ALLPASS" > "$M/.app-review-readiness.json"
OUT="$(bash "$GUARD" "$M" 2>&1)"; RC=$?
rr_has 'Manual checks for apps/kiosk/ios. 7 of 7 attested.*from the workspace file' && [ "$RC" -eq 0 ] && ok "rd-16 an app with no file falls back to the workspace file and says so" || bad "rd-16 an app with no file falls back to the workspace file and says so (rc=$RC)"
rm -rf "$M"
# Only the scanned folder's file is read. Any other one is named, so it is never silently used.
M="$(mktemp -d)"; mkdir -p "$M/apps/mobile/App"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$M/apps/mobile/App/Info.plist"
printf '%s' "$PLIST_EMPTY" > "$M/apps/mobile/App/PrivacyInfo.xcprivacy"
printf 'let a = 1\n' > "$M/apps/mobile/App/A.swift"
printf '{"checked_on":"%s","checks":{"demo_account":"fail"}}' "$TODAY" > "$M/apps/mobile/.app-review-readiness.json"
OUT="$(bash "$GUARD" "$M" 2>&1)"; RC=$?
rr_has 'not read, for example apps/mobile/.app-review-readiness.json' && ! rr_has 'MANUAL-DEMO' && [ "$RC" -eq 0 ] && ok "rd-20 a readiness file in a nested folder is named as not read, never silently used" || bad "rd-20 a readiness file in a nested folder is named as not read, never silently used (rc=$RC)"
rm -rf "$M"
# A readiness file in a dependency or the docs never counts.
M="$(mk_rr_ios "$PP_KEYS" 'let ready = true')"; mkdir -p "$M/node_modules/pkg"
printf '{"checks":{"demo_account":"fail"}}' > "$M/node_modules/pkg/.app-review-readiness.json"
OUT="$(bash "$GUARD" "$M" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && rr_has '^CLEAR\.' && ! rr_has 'MANUAL-DEMO' && ok "rd-23 a readiness file inside node_modules is never read" || bad "rd-23 a readiness file inside node_modules is never read (rc=$RC)"
rm -rf "$M/node_modules"; mkdir -p "$M/docs"; printf '{"checked_on":"%s","checks":{%s}}' "$TODAY" "$ALLPASS" > "$M/docs/.app-review-readiness.json"
OUT="$(APP_STORE_GUARD_REQUIRE_READINESS=1 bash "$GUARD" "$M" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && rr_has 'MANUAL-READINESS-MISSING' && ok "rd-24 a passing file in docs never stands in for the app" || bad "rd-24 a passing file in docs never stands in for the app (rc=$RC)"
rm -rf "$M"
M="$(mktemp -d)"; R="$M/apps/team/products/mobile/release"; mkdir -p "$R/App"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$R/App/Info.plist"
printf '%s' "$PLIST_EMPTY" > "$R/App/PrivacyInfo.xcprivacy"; printf 'let a = 1\n' > "$R/App/A.swift"
printf '{"checked_on":"%s","checks":{"demo_account":"fail"}}' "$TODAY" > "$R/.app-review-readiness.json"
OUT="$(bash "$GUARD" "$M" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && rr_has 'not read, for example apps/team/products/mobile/release' && ok "rd-25 a readiness file six folders deep is named as not read" || bad "rd-25 a readiness file six folders deep is named as not read (rc=$RC)"
rm -rf "$M"
M="$(mk_rr_ios "$PP_KEYS" 'let ready = true')"; mkdir -p "$M/apps/mobile/App"; cp "$M/App/Info.plist" "$M/apps/mobile/App/"
printf '{"checked_on":"%s","checks":{%s}}' "$TODAY" "$ALLPASS" > "$M/.app-review-readiness.json"
printf '{"checked_on":"%s","checks":{"demo_account":"fail"}}' "$TODAY" > "$M/apps/mobile/.app-review-readiness.json"
OUT="$(bash "$GUARD" "$M" 2>&1)"; RC=$?
rr_has 'Manual checks for this project. 7 of 7' && rr_has 'not read, for example apps/mobile/.app-review-readiness.json' && ok "rd-26 the scanned folder's file is used and a nested one is named" || bad "rd-26 the scanned folder's file is used and a nested one is named (rc=$RC)"
rm -rf "$M"

# A long multi-line hook command cannot hide its submit from the detector.
D="$(mk_ios_bad)"
PAYLOAD="$(python3 -c 'import json; print(json.dumps({"tool_name": "Bash", "tool_input": {"command": "fastlane deliver\n" + "echo harmless\n" * 20000}}))')"
OUT="$(printf '%s' "$PAYLOAD" | CLAUDE_PROJECT_DIR="$D" bash "$GUARD" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && rr_has 'App Store Compliance Guard' && ok "hk-1 a submit followed by 20000 lines is still scanned and blocked" || bad "hk-1 a submit followed by 20000 lines is still scanned and blocked (rc=$RC bytes=${#OUT})"
rm -rf "$D"

# A Podfile below iOS 13 is found even when other Podfiles in the tree are fine.
D="$(mk_ios_clean)"; mkdir -p "$D/a" "$D/b" "$D/c" "$D/d"
printf "platform :ios, '11.0'\n" > "$D/a/Podfile"
for x in b c d; do printf "platform :ios, '15.0'\n" > "$D/$x/Podfile"; done
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
rr_has 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' && ok "pf-1 one old Podfile among newer ones is still reported" || bad "pf-1 one old Podfile among newer ones is still reported (rc=$RC)"
rm -rf "$D"
# JS and TS test files (Jest, Vitest, Detox) sit next to the code they test, as *.test.ts or
# *.spec.tsx, and never ship. A localhost or example.com inside one is not a release-build string.
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/src" "$D/integration"
printf '<plist/>' > "$D/App/Info.plist"
printf 'export const api = "https://api.app.com"\n' > "$D/src/api.ts"
printf 'const base = "http://localhost:3000"\nconst email = "user@example.com"\n' > "$D/integration/api.test.ts"
printf 'it("logs in", () => fetch("http://localhost:8081/login"))\n' > "$D/src/login.spec.tsx"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ! rr_has 'BOTH-PLACEHOLDER' && ok "js-test-1 localhost and example.com in *.test.ts and *.spec.tsx files are not release-build strings" || bad "js-test-1 localhost and example.com in *.test.ts and *.spec.tsx files are not release-build strings"
rm -rf "$D"

# The exclusion goes by test-file name only: the same localhost in a file that ships is still flagged.
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/src"
printf '<plist/>' > "$D/App/Info.plist"
printf 'export const api = "http://localhost:3000"\n' > "$D/src/config.ts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-test-2 localhost in a shipping .ts file is still flagged" || bad "js-test-2 localhost in a shipping .ts file is still flagged"
rm -rf "$D"
# A test file that app code imports is bundled and ships, so it is scanned.
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/src"
printf '<plist/>' > "$D/App/Info.plist"
printf 'import {api} from "./api.test";\nexport const load = () => fetch(api);\n' > "$D/src/App.tsx"
printf 'export const api = "http://localhost:3000"\n' > "$D/src/api.test.ts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-test-3 localhost in a test file that app code imports is still flagged" || bad "js-test-3 localhost in a test file that app code imports is still flagged"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/src"
printf '<plist/>' > "$D/App/Info.plist"
printf 'import "./boot.test";\nexport default function App() { return null }\n' > "$D/src/App.tsx"
printf 'fetch("http://localhost:3000/bootstrap")\n' > "$D/src/boot.test.ts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-test-4 a side-effect import of a test file is still scanned" || bad "js-test-4 a side-effect import of a test file is still scanned"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/src"
printf '<plist/>' > "$D/App/Info.plist"
printf 'import {api} from\n"./api.test";\nexport const load = () => fetch(api);\n' > "$D/src/App.tsx"
printf 'export const api = "http://localhost:3000"\n' > "$D/src/api.test.ts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-test-5 an import split over two lines is still scanned" || bad "js-test-5 an import split over two lines is still scanned"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/src"
printf '<plist/>' > "$D/App/Info.plist"
printf 'import remove from\n"./account.test";\nexport const signUp = () => fetch("https://api.app.com/account", {method:"POST"});\nexport const close = () => remove();\n' > "$D/src/App.tsx"
printf 'export default function deleteAccount() {\n  return fetch("https://api.app.com/account", {method:"DELETE"});\n}\n' > "$D/src/account.test.ts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-5.1.1-NO-ACCOUNT-DELETION' && ok "js-test-6 a deletion implemented in an imported test file still counts" || bad "js-test-6 a deletion implemented in an imported test file still counts"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/public"
printf '<plist/>' > "$D/App/Info.plist"
printf '{"appId":"com.acme.app","appName":"Production","webDir":"public"}' > "$D/capacitor.config.json"
printf '<script src="./boot.test.js"></script>\n' > "$D/public/index.html"
printf 'fetch("http://localhost:3000/bootstrap")\n' > "$D/public/boot.test.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-test-7 a test file loaded by a web page script tag is still scanned" || bad "js-test-7 a test file loaded by a web page script tag is still scanned"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/public"
printf '<plist/>' > "$D/App/Info.plist"
printf '{"appId":"com.acme.app","appName":"Production","webDir":"public"}' > "$D/capacitor.config.json"
printf '<script src="./boot.test.js?v=1"></script>\n' > "$D/public/index.html"
printf 'fetch("http://localhost:3000/bootstrap")\n' > "$D/public/boot.test.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-test-8 a cache-busted script URL to a test file is still scanned" || bad "js-test-8 a cache-busted script URL to a test file is still scanned"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/src"
printf '<plist/>' > "$D/App/Info.plist"
printf 'import Account from "./Account.vue";\nexport default Account;\n' > "$D/src/main.ts"
printf 'export const signUp = () => fetch("https://api.app.com/account", {method:"POST"});\n' > "$D/src/signup.ts"
printf 'export function deleteAccount() {\n  return fetch("https://api.app.com/account", {method:"DELETE"});\n}\n' > "$D/src/account.test.ts"
printf '<script setup lang="ts">\nimport { signUp } from "./signup";\nimport { deleteAccount } from "./account.test";\n</script>\n' > "$D/src/Account.vue"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-5.1.1-NO-ACCOUNT-DELETION' && ok "js-test-9 a test file imported by a Vue component is still scanned" || bad "js-test-9 a test file imported by a Vue component is still scanned"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/public"
printf '<plist/>' > "$D/App/Info.plist"
printf '{"appId":"com.acme.app","appName":"Production","webDir":"public"}' > "$D/capacitor.config.json"
printf '<script src=./boot.test.js></script>\n' > "$D/public/index.html"
printf 'fetch("http://localhost:3000/bootstrap")\n' > "$D/public/boot.test.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-test-10 an unquoted script src to a test file is still scanned" || bad "js-test-10 an unquoted script src to a test file is still scanned"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/public"
printf '<plist/>' > "$D/App/Info.plist"
printf '{"appId":"com.acme.app","appName":"Production","webDir":"public"}' > "$D/capacitor.config.json"
printf 'import "./boot.test.js";\n' > "$D/public/main.mjs"
printf 'fetch("http://localhost:3000/bootstrap")\n' > "$D/public/boot.test.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-test-11 a test file imported by a .mjs module is still scanned" || bad "js-test-11 a test file imported by a .mjs module is still scanned"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/src" "$D/tests"
printf '<plist/>' > "$D/App/Info.plist"
printf 'export const a = "https://api.app.com"\n' > "$D/src/api.ts"
printf 'const b = "http://localhost:3000"\n' > "$D/src/api.test.ts"
printf '<script src="../src/api.test.ts"></script>\n' > "$D/tests/index.html"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-test-12 a test runner page under tests/ does not keep test files" || bad "js-test-12 a test runner page under tests/ does not keep test files"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/src/handlers"
printf '<plist/>' > "$D/App/Info.plist"
printf 'export const handlers = import.meta.glob("./handlers/*.ts", { eager: true });\n' > "$D/src/main.ts"
printf 'fetch("http://localhost:3000/bootstrap")\n' > "$D/src/handlers/bootstrap.test.ts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-test-13 a glob import keeps test files in the scan" || bad "js-test-13 a glob import keeps test files in the scan"
rm -rf "$D"
P="$(mktemp -d)"; D="$P/DrivingTests"; mkdir -p "$D/App" "$D/src"
printf '<plist/>' > "$D/App/Info.plist"
printf 'import Account from "./Account.vue";\nexport default Account;\n' > "$D/src/main.ts"
printf '<script setup>\nimport { base } from "./api.test";\n</script>\n' > "$D/src/Account.vue"
printf 'export const base = "http://localhost:3000"\n' > "$D/src/api.test.ts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-test-14 a project folder named like a test folder is still searched" || bad "js-test-14 a project folder named like a test folder is still searched"
rm -rf "$P"
D="$(mktemp -d)"; mkdir -p "$D/ios/App" "$D/app"
printf '<plist/>' > "$D/ios/App/Info.plist"
printf '{"name":"t","dependencies":{"expo":"52.0.0","expo-router":"4.0.0","react-native":"0.76.0"}}\n' > "$D/package.json"
printf 'export default function Home() { return null }\n' > "$D/app/index.tsx"
printf 'export default function T() { fetch("http://localhost:3000/x"); return null }\n' > "$D/app/debug.test.tsx"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-test-15 an Expo Router test file under app/ is still scanned" || bad "js-test-15 an Expo Router test file under app/ is still scanned"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/ios/App" "$D/app" "$D/src"
printf '<plist/>' > "$D/ios/App/Info.plist"
printf '{"name":"t","dependencies":{"expo":"52.0.0","expo-router":"4.0.0","react-native":"0.76.0"}}\n' > "$D/package.json"
printf 'export default function Home() { return null }\n' > "$D/app/index.tsx"
printf 'const b = "http://localhost:3000"\n' > "$D/src/api.test.ts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-test-16 an Expo Router test file outside app/ is still skipped" || bad "js-test-16 an Expo Router test file outside app/ is still skipped"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/src"
printf '<plist/>' > "$D/App/Info.plist"
printf 'export const signUp = () => fetch("https://api.app.com/account", {method:"POST"});\n' > "$D/src/auth.ts"
printf '<script setup>\nconst deleteAccount = () => fetch("https://api.app.com/account", {method:"DELETE"})\n</script>\n' > "$D/src/DeleteAccount.vue"
printf 'import { deleteAccount } from "./account";\ntest("deleteAccount", () => deleteAccount());\n' > "$D/src/auth.test.ts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-5.1.1-NO-ACCOUNT-DELETION' && ok "js-test-17 a test file still counts as deletion evidence" || bad "js-test-17 a test file still counts as deletion evidence"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/src/gen"
printf '<plist/>' > "$D/App/Info.plist"
i=1; while [ $i -le 5200 ]; do echo "export const v$i = $i" > "$D/src/gen/f$i.ts"; i=$((i+1)); done
echo 'const s = "lorem ipsum dolor"' > "$D/src/aaa.ts"; echo 'const x = 1' > "$D/src/z.test.ts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'BOTH-PLACEHOLDER' && ok "js-test-18 a placeholder is still found when more than 5000 files are scanned" || bad "js-test-18 a placeholder is still found when more than 5000 files are scanned"
rm -rf "$D"
# Issue #2397. The staging-host finding names the string that fired, and text that never ships is not read.
mk_ship() {  # an iOS app whose Net.swift holds $1
  local d; d="$(mktemp -d)"; mkdir -p "$d/App"
  printf '<plist/>' > "$d/App/Info.plist"
  printf '%s\n' "$1" > "$d/App/Net.swift"
  echo "$d"
}
mk_rn_ship() {  # a React Native app whose src/$1 holds $2
  local d; d="$(mktemp -d)"; mkdir -p "$d/ios/App" "$d/src"
  printf '<plist/>' > "$d/ios/App/Info.plist"
  printf '{"name":"t","dependencies":{"react-native":"0.80.0"}}\n' > "$d/package.json"
  printf '%s\n' "$2" > "$d/src/$1"
  echo "$d"
}
sh_at() { grep -q -e "^      file\. $1\$" <<<"$(grep -A1 -e 'APPLE-2.1-STAGING-BACKEND' <<<"$OUT")"; }
# 2459 a hit near the top of a 2 MB output. A pipe into grep -q dies of SIGPIPE here and reads it as a miss.
SAVED_OUT="$OUT"
OUT="$(printf '  [HIGH] APPLE-2.1-STAGING-BACKEND x\n      file. App/X.swift:4\n'; head -c 2000000 /dev/zero | tr '\0' 'x' | fold -w 100)"
[ "${#OUT}" -gt 65536 ] && rr_has 'STAGING-BACKEND' && sh_at 'App/X\.swift:4' && grep -q 'STAGING-BACKEND' <<<"$OUT" \
  && grep -q 'file\. App/X\.swift:4' <<<"$(grep -A1 'STAGING-BACKEND' <<<"$OUT")" && ok "2459-1 the helpers and the inline here-string form find a top hit in a 2 MB output" || bad "2459-1 the helpers and the inline here-string form find a top hit in a 2 MB output"
OUT="$SAVED_OUT"; unset SAVED_OUT
# 2459 the suite itself holds no pipe into a quiet grep outside a comment, so a reverted assertion fails here.
PIPED="$(grep -nE '\|[[:space:]]*grep[[:space:]]+(-[A-Za-z]*q|--quiet)' "$HERE/app-store-compliance-guard-test.sh" | grep -vE '^[0-9]+:[[:space:]]*#')"
[ -z "$PIPED" ] && ok "2459-2 no assertion pipes into grep -q" || bad "2459-2 no assertion pipes into grep -q: $(head -3 <<<"$PIPED")"
D="$(mk_ship 'import Foundation

let base = "http://localhost:3000"')"
printf '// Run the mock server on localhost before testing\nlet x = 1\n' > "$D/App/Notes.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'App/Net.swift:3' && ok "ptr-1 the finding names the string, not a comment in another file" || bad "ptr-1 the finding names the string, not a comment in another file"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'export const api = "http://localhost:3000";')"
printf "const db = 'postgres://localhost:1/x'\n" > "$D/src/a.test.ts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.ts:1' && ok "ptr-2 the finding names the shipping file, not a test file the check leaves out" || bad "ptr-2 the finding names the shipping file, not a test file the check leaves out"
rm -rf "$D"
D="$(mk_ship '#if DEBUG
let local = "http://localhost:1"
#endif
let api = "https://staging.acme.io"')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'App/Net.swift:4' && ok "ptr-3 the line number counts the lines of a removed DEBUG block" || bad "ptr-3 the line number counts the lines of a removed DEBUG block"
rm -rf "$D"
# Issue #2413. A host quoted inside a comment is not a release string. A string that holds // is still one.
cmt_case() {  # name, expect (1 fires / 0 silent), Net.swift body after the api line
  D="$(mk_ship "let api = \"https://api.acme.io\"
$3")"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  if rr_has 'APPLE-2.1-STAGING-BACKEND'; then got=1; else got=0; fi
  [ "$got" -eq "$2" ] && ok "$1" || bad "$1"
  rm -rf "$D"
}
cmt_case "cmt-1 a host quoted in a /// doc comment stays silent" 0 '/// The host, e.g. "localhost:8080"'
cmt_case "cmt-2 a host quoted in a // comment stays silent" 0 '// Point at "http://localhost:3000" when debugging'
cmt_case "cmt-3 a host quoted in a one-line /* */ comment stays silent" 0 '/* old: "https://staging.acme.io" */'
cmt_case "cmt-4 a host quoted in a multi-line /* */ comment stays silent" 0 '/*
 * Dev server: "http://localhost:3000"
 */'
cmt_case "cmt-5 a localhost string still fires" 1 'let dev = "http://localhost:3000"'
cmt_case "cmt-6 a localhost string with a trailing comment still fires" 1 'let dev = "http://localhost:3000" // TODO prod'
cmt_case "cmt-7 a string that holds // before the host still fires" 1 'let note = "see // http://localhost:3000"'
cmt_case "cmt-8 a string after a closed /* */ comment on the same line still fires" 1 '/* dev */ let dev = "http://localhost:3000"'
D="$(mk_ship '/// e.g. "localhost:8080"
let api = "https://staging.acme.io"')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'App/Net.swift:2' && ok "cmt-9 the finding names the string, not the comment above it" || bad "cmt-9 the finding names the string, not the comment above it"
rm -rf "$D"
# Issue #2498. A Swift host comparison or SMTP greeting does not set the connection target.
cmt_case "2498-1 a normalized host comparison stays silent" 0 'let local = host.lowercased() == "localhost"'
cmt_case "2498-2 a host inequality stays silent" 0 'guard host != "localhost" else { return }'
cmt_case "2498-3 a reversed comparison stays silent" 0 'let local = "localhost" == host.lowercased()'
cmt_case "2498-4 the SMTP greeting fallback stays silent" 0 'let smtp = SMTP(
    hostname: configuration.host,
    port: configuration.port,
    domainName: configuration.from.split(separator: "@").last.map(String.init) ?? "localhost"
)'
cmt_case "2498-5 a host assignment still fires" 1 'let host = "localhost"'
cmt_case "2498-6 a local URL still fires" 1 'let url = URL(string: "http://localhost:8080")'
cmt_case "2498-7 a comparison must not hide a target on the same line" 1 'let local = host.lowercased() == "localhost"; let endpoint = "localhost"'
cmt_case "2498-8 a domainName fallback outside SMTP still fires" 1 'let server = Server(hostname: configuration.host, domainName: overrideHost ?? "localhost")'
cmt_case "2498-9 the SMTP connection host still fires" 1 'let smtp = SMTP(hostname: "localhost", domainName: "mail.acme.io")'
D="$(mk_ship 'let local = host.lowercased() == "localhost"
let endpoint = "http://localhost:8080"')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'App/Net.swift:2' && ok "2498-10 the finding names the endpoint below the comparison" || bad "2498-10 the finding names the endpoint below the comparison"
rm -rf "$D"
D="$(mk_ship 'let mail = SMTP(hostname: configuration.host, domainName: {
    let endpoint = overrideHost ?? "localhost"
    return greetingFrom(endpoint)
}())')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'App/Net.swift:2' && ok "2498-11 a host inside a closure still fires" || bad "2498-11 a host inside a closure still fires"
rm -rf "$D"
D="$(mk_ship '/*
SMTP(hostname: configuration.host, domainName: name
*/
let endpoint = overrideHost ?? "localhost"')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'App/Net.swift:4' && ok "2498-12 an incomplete example must not hide a host below it" || bad "2498-12 an incomplete example must not hide a host below it"
rm -rf "$D"
cmt_case "2498-13 a typed domainName declaration still fires" 1 '/*
SMTP(hostname: configuration.host,
*/
let domainName: String = overrideHost ?? "localhost"'
cmt_case "2498-14 a host after an inline example still fires" 1 '/* SMTP(hostname: host, domainName: name */ let endpoint = overrideHost ?? "localhost"'
# A longer operator can assign, so only == and != count as a comparison.
cmt_case "2498-22 a custom operator that ends in == still fires" 1 'config.host <== "localhost"'
cmt_case "2498-23 a custom operator that starts with == still fires" 1 'let r = "localhost" ==> config.host'
cmt_case "2498-24 an unspaced comparison stays silent" 0 'let local = host=="localhost" || "localhost"!=other'
cmt_case "2498-25 a host in another type named like SMTP still fires" 1 'let smtp = MySMTP(hostname: configuration.host, domainName: name ?? "localhost")'
cmt_case "2498-26 the hostname of one SMTP does not excuse the next one" 1 'let a = SMTP(hostname: configuration.host); let b = SMTP(domainName: name ?? "localhost")'
cmt_case "2498-27 a fallback of a whole nested argument still fires" 1 'let smtp = SMTP(hostname: configuration.host, options: Options(domainName: name) ?? "localhost")'
cmt_case "2498-28 a host at the end of a line inside a closure still fires" 1 'let smtp = SMTP(hostname: configuration.host, domainName: { let endpoint = override ?? "localhost"
 return greeting(endpoint) }())'
cmt_case "2498-29 SMTP.init is the same initializer" 0 'let smtp = SMTP.init(hostname: configuration.host, domainName: name ?? "localhost")'
cmt_case "2498-30 a greeting in a file with CRLF line ends stays silent" 0 "$(printf 'let smtp = SMTP(\r\n    hostname: configuration.host,\r\n    domainName: name ?? "localhost"\r\n)\r')"
cmt_case "2498-31 a generated line over 16384 characters keeps the plain scan" 1 "let pad = \"$(printf '%016400d' 0)\"; let local = host == \"localhost\""
# Every condition on the SMTP greeting has a case that fires without it.
cmt_case "2498-15 a domainName fallback with no hostname still fires" 1 'let smtp = SMTP(domainName: name ?? "localhost")'
cmt_case "2498-16 a plain localhost domainName still fires" 1 'let smtp = SMTP(hostname: configuration.host, domainName: "localhost")'
cmt_case "2498-17 a fallback in the argument after domainName still fires" 1 'let smtp = SMTP(hostname: configuration.host, domainName: name, relay ?? "localhost")'
cmt_case "2498-18 a fallback that goes on past localhost still fires" 1 'let smtp = SMTP(hostname: configuration.host, domainName: name ?? "localhost" + suffix)'
cmt_case "2498-19 a fallback inside a nested call still fires" 1 'let smtp = SMTP(hostname: configuration.host, domainName: pick(first: name ?? "localhost"))'
cmt_case "2498-20 a domainName of a nested initializer still fires" 1 'let smtp = SMTP(hostname: configuration.host, options: Options(domainName: name ?? "localhost"))'
D="$(mk_ship 'let endpoint = "localhost"')"; BINAWK="$(mktemp -d)"
printf '#!/bin/bash\ncase "$*" in *destinations*) exit 2 ;; esac\nexec %s "$@"\n' "$(command -v awk)" > "$BINAWK/awk"; chmod +x "$BINAWK/awk"
OUT="$(PATH="$BINAWK:$PATH" bash "$GUARD" "$D" 2>&1)"
sh_at 'App/Net.swift:1' && ok "2498-21 a Swift file still fires when the awk pass fails" || bad "2498-21 a Swift file still fires when the awk pass fails"
rm -rf "$D" "$BINAWK"
# A sandbox that allows writes only in TMPDIR, run with the bash 3.2 that macOS ships.
D="$(mk_ship 'let endpoint = "localhost"')"; SW="$(cd "$(mktemp -d)" && pwd -P)"
SWP="(version 1)(allow default)(deny file-write*)(allow file-write* (subpath \"$SW\") (subpath \"/dev\"))"
if command -v sandbox-exec >/dev/null 2>&1 && sandbox-exec -p "$SWP" /usr/bin/true 2>/dev/null; then
  OUT="$(sandbox-exec -p "$SWP" /usr/bin/env TMPDIR="$SW" /bin/bash "$GUARD" "$D" 2>&1)"
  sh_at 'App/Net.swift:1' && ok "2498-32 a Swift host still fires where only TMPDIR can be written" || bad "2498-32 a Swift host still fires where only TMPDIR can be written"
fi
rm -rf "$D" "$SW"
D="$(mk_rn_ship api.ts '// Point at "http://localhost:3000" when debugging
export const api = "https://api.acme.io";')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "cmt-10 a host quoted in a TypeScript comment stays silent" || bad "cmt-10 a host quoted in a TypeScript comment stays silent"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'export const api = "http://localhost:3000"; // dev')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "cmt-11 a TypeScript localhost string with a trailing comment still fires" || bad "cmt-11 a TypeScript localhost string with a trailing comment still fires"
rm -rf "$D"
D="$(mk_rn_ship store.js 'class Store {
  * load() { return fetch("http://localhost:3000"); }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/store.js:2' && ok "cmt-12 a generator method that starts with * is code, not a comment line" || bad "cmt-12 a generator method that starts with * is code, not a comment line"
rm -rf "$D"
D="$(mk_rn_ship api.js 'x')"; printf '// Caf\351 settings\nconst api = "http://localhost:3000";\n' > "$D/src/api.js"
OUT="$(LC_ALL=en_US.UTF-8 bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.js:2' && ok "cmt-13 a non-UTF-8 byte in a comment does not hide the file under a UTF-8 locale" || bad "cmt-13 a non-UTF-8 byte in a comment does not hide the file under a UTF-8 locale"
rm -rf "$D"
D="$(mk_rn_ship api.js 'const commentChars = /[/*]/g;
const api = "http://localhost:3000";')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.js:2' && ok "cmt-14 a /* inside a regex literal does not hide the lines after it" || bad "cmt-14 a /* inside a regex literal does not hide the lines after it"
rm -rf "$D"
D="$(mk_ship '#if DEBUG
let text = #"""
/*
"""#
#endif
let api = "http://localhost:3000"')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'App/Net.swift:6' && ok "cmt-15 a /* inside a Swift raw multiline string does not hide the lines after it" || bad "cmt-15 a /* inside a Swift raw multiline string does not hide the lines after it"
rm -rf "$D"
# Issue #2402. JS and TS strings in every quote style, read by @babel/parser from the scanned app.
# CI installs @babel/parser globally. Elsewhere set BABEL_PARSER_DIR, or these print SKIP. The guard reads it
# from BABEL_PARSER_DIR or the global npm root, never from the scanned app.
BABEL_PARSER_DIR="${BABEL_PARSER_DIR:-$(npm root -g 2>/dev/null)/@babel/parser}"; export BABEL_PARSER_DIR
mk_js() { mk_rn_ship "$@"; }  # a React Native app whose src/$1 holds $2
plant_parser() {  # $1 app. A fake @babel/parser in its node_modules that leaves a MARKER file when loaded
  mkdir -p "$1/node_modules/@babel/parser"
  printf '{"name":"@babel/parser","main":"index.js"}\n' > "$1/node_modules/@babel/parser/package.json"
  printf 'require("fs").writeFileSync(require("path").join(__dirname, "MARKER"), "ran");\nmodule.exports = {};\n' > "$1/node_modules/@babel/parser/index.js"
}
js_case() {  # name, expect (file:line that fires, or 0 for silent), file name, file content
  local d; d="$(mk_js "$3" "$4")"
  OUT="$(bash "$GUARD" "$d" 2>&1)"
  if [ "$2" = 0 ]; then ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "$1" || bad "$1"
  else sh_at "$2" && ok "$1" || bad "$1"; fi
  rm -rf "$d"
}
if command -v node >/dev/null 2>&1 && [ -f "$BABEL_PARSER_DIR/package.json" ]; then
  js_case "js-1 a single-quoted staging URL fires" src/api.ts:1 api.ts "export const api = 'https://staging.acme.io';"
  js_case "js-2 a template-literal localhost URL fires" src/api.ts:2 api.ts 'const port = 3000;
export const api = `http://localhost:${port}/v1`;'
  js_case "js-3 a host after a nested \${...} in a template fires" src/api.ts:1 api.ts 'export const api = `${`https://`}${"x"}staging.acme.io/${1 + 1}`;'
  js_case "js-4 a single-quoted URL in a JSX attribute fires" src/App.tsx:1 App.tsx "export const A = () => <WebView source={{ uri: 'http://localhost:8081' }} />;"
  js_case "js-5 a double-quoted URL still fires" src/api.js:1 api.js 'export const api = "http://localhost:3000";'
  # Issue #2378, the exact two forms it reported. Fixed by #2423, pinned here.
  js_case "js-5a the single-quoted localhost from #2378 fires" src/api.ts:1 api.ts "export const api = 'http://localhost:3000';"
  js_case "js-5b the plain template-literal localhost from #2378 fires" src/api.ts:1 api.ts 'export const api = `http://localhost:3000`;'
  js_case "js-6 a host in a comment after an apostrophe string stays silent" 0 api.ts "const s = \"don't\"; // try 'http://localhost:3000'
export const api = 'https://api.acme.io';"
  js_case "js-7 JSX text that quotes a host stays silent" 0 App.tsx 'export const A = () => <Text>Open "http://localhost:3000" in a browser</Text>;'
  js_case "js-8 a multi-line union type alias with a leading | stays silent" 0 env.ts "type Env =
  | 'https://staging.acme.io'
  | 'https://api.acme.io';
export const env: Env = 'https://api.acme.io';"
  # Each b case repeats its test with double quotes, which the scan without the parser reads and flags (#2450).
  js_case "js-8b the same union type alias in double quotes stays silent" 0 env.ts 'type Env =
  | "https://staging.acme.io"
  | "https://api.acme.io";
export const env: Env = "https://api.acme.io";'
  js_case "js-9 an interface with generic arguments stays silent" 0 cfg.ts "interface Cfg extends Base<'http://localhost:1'> { url: 'http://localhost:3000' }
export const n = 1;"
  js_case "js-9b the same interface in double quotes stays silent" 0 cfg.ts 'interface Cfg extends Base<"http://localhost:1"> { url: "http://localhost:3000" }
export const n = 1;'
  js_case "js-10 typeof in a type position stays silent" 0 map.ts "const MAP = { a: 1 };
type K = (typeof MAP)['http://localhost:3000'];
export const k = 1;"
  js_case "js-11 a regex literal with quotes stays silent" 0 re.js 'export const re = /"http:\/\/localhost:3000"/;'
  js_case "js-12 an import path stays silent" 0 api.ts "import cfg from './staging.config';
export default cfg;"
  js_case "js-13 a Flow type alias stays silent, its code string fires" src/api.js:3 api.js "// @flow
type T = 'http://localhost:1';
export const api = 'https://staging.acme.io';"
  js_case "js-14 a file Babel cannot parse falls back to the double-quoted grep" src/api.js:2 api.js 'export const = {
const api = "http://localhost:3000";'
  js_case "js-16 a string in a TypeScript namespace fires, a declare module stays silent" src/api.ts:2 api.ts "declare module 'x' { const u: 'http://localhost:1'; }
namespace Cfg { export const api = 'https://staging.acme.io'; }"
  D="$(mk_js index.ts "import './api.test';")"
  printf "const a = 'http://localhost:1';\n" > "$D/src/api.test.ts"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-17 a single-quoted host in an imported test file stays silent" || bad "js-17 a single-quoted host in an imported test file stays silent"
  printf "const a = 'http://localhost:1';\nconst b = \"http://localhost:2\";\n" > "$D/src/api.test.ts"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  sh_at 'src/api.test.ts:2' && ok "js-18 a double-quoted host in an imported test file still fires, as before" || bad "js-18 a double-quoted host in an imported test file still fires, as before"
  rm -rf "$D"
  D="$(mk_js api.ts "export const api = 'https://api.acme.io';")"
  printf "export default { use: { baseURL: 'http://localhost:8100' } };\n" > "$D/playwright.config.ts"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-19 a single-quoted host in playwright.config.ts stays silent" || bad "js-19 a single-quoted host in playwright.config.ts stays silent"
  rm -rf "$D"
  D="$(mk_js api.ts "export const api = 'https://api.acme.io';")"
  mkdir -p "$D/src/url" "$D/detox"
  printf "export const u = 'http://localhost:8065';\n" > "$D/src/url/test.ts"
  printf "export const c = 'http://localhost:3000';\n" > "$D/src/TestCtrls.e2e.tsx"
  printf "module.exports = 'http://localhost:3000';\n" > "$D/detox/server.js"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-20 single-quoted hosts in test.ts, .e2e.tsx and detox/ stay silent" || bad "js-20 single-quoted hosts in test.ts, .e2e.tsx and detox/ stay silent"
  rm -rf "$D"
  js_case "js-21 a single-quoted require() path stays silent" 0 api.js "const cfg = require('./staging.config');
module.exports = cfg;"
  js_case "js-22 a single-quoted dynamic import() path stays silent" 0 api.ts "export const m = import('./staging.config');"
  js_case "js-23 a double-quoted require() path stays silent too" 0 api.js 'const cfg = require("./staging.config");
module.exports = cfg;'
  js_case "js-24 a URL passed to fetch() still fires" src/api.ts:1 api.ts "export const r = fetch('http://localhost:3000');"
  # RequireJS (common in Cordova apps) configures its loader with require.config(), whose first argument
  # is an options object that can hold a real backend URL, so only require.resolve() names a module path.
  js_case "js-25 a double-quoted URL in require.config() still fires" src/api.js:1 api.js 'require.config({baseUrl: "http://localhost:3000/scripts"});'
  js_case "js-26 a single-quoted URL in require.config() fires" src/api.js:1 api.js "require.config({baseUrl: 'http://localhost:3000/scripts'});"
  js_case "js-27 a single-quoted require.resolve() path stays silent" 0 api.js "const p = require.resolve('./staging.config');
module.exports = p;"
  # #2423 review. Only a relative or bare module specifier is a module path. A URL, or any other expression, is read.
  js_case "js-28 a template-literal require.resolve() path stays silent" 0 loader.js "const p = require.resolve(\`./staging.config\`);
module.exports = p;"
  js_case "js-29 a require['resolve']() path stays silent" 0 loader.js "const p = require['resolve']('./staging.config');
module.exports = p;"
  js_case "js-30 a URL passed to import() still fires" src/loader.js:1 loader.js 'export const widget = import(/* webpackIgnore: true */ "http://localhost:3000/widget.js");'
  js_case "js-31 a URL inside an expression passed to import() still fires" src/loader.js:1 loader.js 'export const mod = import(fetch("http://localhost:3000/module-name").then(r => r.text()));'
  js_case "js-32 a URL passed to require() still fires" src/loader.js:1 loader.js 'const w = require("http://localhost:3000/widget.js");'
  js_case "js-33 a URL in a static import still fires" src/loader.js:1 loader.js 'import "http://localhost:3000/polyfill.js";'
  js_case "js-34 an AMD require() array of module paths stays silent" 0 loader.js "require(['./staging.config'], callback);"
  js_case "js-35 a require() path built with + stays silent" 0 loader.js "const c = require('./staging.config.' + platform);"
  js_case "js-36 an import() path built with + stays silent" 0 loader.js "const c = await import('./staging.config.' + platform);"
  js_case "js-37 a require.resolve() path built with + stays silent" 0 loader.js "const p = require.resolve('./staging.config.' + platform);"
  js_case "js-38 a URL in the callback of an AMD require() still fires" src/loader.js:1 loader.js "require(['./staging.config'], function () { fetch('http://localhost:3000'); });"
  js_case "js-39 a host inside an import() template that starts with https:// still fires" src/widget.js:1 widget.js 'export const widget = import(/* webpackIgnore: true */ `https://${process.env.WIDGET_HOST || "staging.acme.io"}/widget.js`);'
  js_case "js-40 a host after a built scheme in an import() template still fires" src/widget.js:1 widget.js 'export const widget = import(`${proto}://${process.env.WIDGET_HOST || "staging.acme.io"}/widget.js`);'
  js_case "js-41 a host in an import() concatenation that starts with // still fires" src/widget.js:1 widget.js 'export const widget = import("//" + (process.env.WIDGET_HOST || "staging.acme.io") + "/widget.js");'
  js_case "js-42 a template module path without a URL stays silent" 0 loader.js 'const c = await import(`./staging.config.${platform}.js`);'
  js_case "js-43 a host passed to a call inside import() still fires" src/loader.js:1 loader.js 'const url = host => `https://${host}/widget.js`; export const widget = import(/* webpackIgnore: true */ url("staging.acme.io"));'
  js_case "js-44 a host in an object inside require() still fires" src/loader.js:1 loader.js "const w = require(widgetPath({ host: 'staging.acme.io' }));"
  js_case "js-45 a host passed to a call in an AMD require() array still fires" src/loader.js:1 loader.js "require([widgetPath('staging.acme.io')], callback);"
  js_case "js-46 a host in an array inside import() still fires" src/loader.js:1 loader.js "export const w = import(pick(['staging.acme.io', 'api.acme.io']));"
  js_case "js-47 the branches of a conditional require() path stay silent" 0 loader.js "const c = require(dev ? './staging.config' : './prod.config');"
  js_case "js-48 a fallback in a require() path stays silent" 0 loader.js "const c = require(process.env.CFG_PATH || './staging.config');"
  js_case "js-49 a host after a scheme held in a variable in an import() template still fires" src/loader.js:1 loader.js 'const scheme = "https://"; export const widget = import(/* webpackIgnore: true */ `${scheme}${process.env.WIDGET_HOST || "staging.acme.io"}/widget.js`);'
  D="$(mk_js api.ts "export const api = 'https://api.acme.io';")"
  printf "const path = require('path'); module.exports = require(path.join(__dirname, './staging.config.js'));\n" > "$D/app.config.js"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-50 a path.join() file path inside require() stays silent" || bad "js-50 a path.join() file path inside require() stays silent"
  rm -rf "$D"
  js_at() {  # name, expect, path from the app root, content. Like js_case, for a file outside src/
    local d; d="$(mk_js api.ts "export const api = 'https://api.acme.io';")"
    mkdir -p "$(dirname "$d/$3")"; printf '%s\n' "$4" > "$d/$3"
    OUT="$(bash "$GUARD" "$d" 2>&1)"
    if [ "$2" = 0 ]; then ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "$1" || bad "$1"
    else sh_at "$2" && ok "$1" || bad "$1"; fi
    rm -rf "$d"
  }
  # #2423 review. A backslash in a file name, and the dev-only configs, stories and test setup files.
  js_case "js-55 a double-quoted host in a file whose name has a backslash fires" 'src/a\\b.js:1' 'a\b.js' 'export const a = "http://localhost:3000";'
  js_case "js-56 a single-quoted host in a file whose name has a backslash fires" 'src/a\\b.js:1' 'a\b.js' "export const a = 'http://localhost:3000';"
  js_at "js-57 a double-quoted host in next.config.js env fires, as on main" next.config.js:1 next.config.js "module.exports = { env: { API: \"http://localhost:3000\" } };"
  js_at "js-58 a double-quoted host in next.config.js still fires, as on main" next.config.js:1 next.config.js 'module.exports = { env: { API: "http://localhost:3000" } };'
  js_at "js-59 a single-quoted host in vue.config.js stays silent" 0 vue.config.js "module.exports = { devServer: { proxy: 'http://localhost:8080' } };"
  js_at "js-60 a single-quoted host under devServer in nuxt.config.ts stays silent" 0 nuxt.config.ts "export default { devServer: { url: 'http://localhost:3000' } };"
  js_at "js-61 a double-quoted host outside devServer in svelte.config.js fires, as on main" svelte.config.js:1 svelte.config.js "export default { kit: { dev: \"http://localhost:5173\" } };"
  js_at "js-62 a single-quoted host in .storybook/main.js stays silent" 0 .storybook/main.js "module.exports = { url: 'http://localhost:6006' };"
  js_at "js-63 a single-quoted host in a stories file stays silent" 0 src/Button.stories.tsx "export const u = 'http://localhost:6006';"
  js_at "js-64 a single-quoted host in setupTests.ts stays silent" 0 src/setupTests.ts "global.API = 'http://localhost:3000';"
  js_at "js-65 a single-quoted host in jest.setup.js stays silent" 0 jest.setup.js "global.API = 'http://localhost:3000';"
  js_at "js-66 a single-quoted host in vitest.setup.ts stays silent" 0 vitest.setup.ts "global.API = 'http://localhost:3000';"
  js_at "js-67 a single-quoted host in an Expo app.config.js still fires" app.config.js:1 app.config.js "export default { extra: { api: 'http://localhost:3000' } };"
  js_at "js-68 a single-quoted host in capacitor.config.ts still fires" capacitor.config.ts:1 capacitor.config.ts "export default { server: { url: 'http://localhost:3000' } };"
  js_at "js-69 a single-quoted host in bundled Capacitor web assets still fires, as double quotes do on main" ios/App/App/public/assets/vendor.js:1 ios/App/App/public/assets/vendor.js "var u = 'http://localhost:3000';"
  # Module paths in new URL(), import.meta, require.context and the jest and vi mocks, only in the first argument.
  js_case "js-70 a worker path in new URL() with import.meta.url stays silent" 0 a.js "const w = new URL('./staging.worker.js', import.meta.url);"
  js_case "js-71 a host URL in new URL() with import.meta.url still fires" src/a.js:1 a.js "const w = new URL('https://staging.acme.io/x', import.meta.url);"
  js_case "js-72 a path in import.meta.glob() stays silent" 0 a.js "const m = import.meta.glob('./staging.config.js');"
  js_case "js-73 a path in import.meta.resolve() stays silent" 0 a.js "const m = import.meta.resolve('./staging.config.js');"
  js_case "js-74 a path in require.context() stays silent" 0 a.js "const ctx = require.context('./staging.config.js');"
  js_case "js-75 a path in jest.mock() stays silent" 0 a.js "jest.mock('./staging.api');"
  js_case "js-76 a path in jest.requireActual() stays silent" 0 a.js "const a = jest.requireActual('./staging.api');"
  js_case "js-77 a path in vi.mock() stays silent" 0 a.js "vi.mock('./staging.api');"
  js_case "js-78 a path in vi.importActual() stays silent" 0 a.js "const a = vi.importActual('./staging.api');"
  js_case "js-79 a host in a jest.mock() factory still fires" src/a.js:1 a.js "jest.mock('./api', () => ({ base: 'https://staging.acme.io' }));"
  js_case "js-80 a host as the first argument of jest.mock() still fires" src/a.js:1 a.js "jest.mock('staging.acme.io');"
  # A template or + path that starts with a variable and ends in a source file name.
  js_case "js-81 a template require() path after a dir variable stays silent" 0 a.js 'const c = require(`${dir}/staging.config.js`);'
  js_case "js-82 a concatenated require() path after a dir variable stays silent" 0 a.js "const c = require(base + '/staging.config.js');"
  js_case "js-83 a host glued to a variable in a require() path still fires" src/a.js:1 a.js "const w = require(base + 'staging.acme.io/w.js');"
  js_case "js-84 a host folder after a dir variable in a require() path still fires" src/a.js:1 a.js 'const c = require(`${dir}/staging.acme.io/w.js`);'
  js_case "js-85 a host after a scheme variable and // in an import() template still fires" src/a.js:1 a.js 'const w = import(`${scheme}//staging.acme.io/widget.js`);'
  # #2423 round 2. Framework configs ship values, only devServer and proxy settings are dev-only.
  js_at "js-86 a double-quoted staging host in Nuxt runtimeConfig.public fires, as on main" nuxt.config.ts:1 nuxt.config.ts "export default defineNuxtConfig({ runtimeConfig: { public: { api: \"https://staging.acme.io\" } } });"
  js_at "js-87 a double-quoted staging host in Next env fires, as on main" next.config.js:1 next.config.js "module.exports = { env: { API: \"https://staging.acme.io\" } };"
  js_at "js-88 a double-quoted staging host in a Vite define fires, as on main" vite.config.ts:1 vite.config.ts "export default { define: { __API__: JSON.stringify(\"https://staging.acme.io\") } };"
  js_at "js-89 a next.config.js inside app source is scanned in full" src/config/next.config.js:1 src/config/next.config.js "module.exports = { devServer: { proxy: 'https://staging.acme.io' } };"
  js_at "js-90 a double-quoted devServer proxy in vue.config.js fires, as on main" vue.config.js:1 vue.config.js 'module.exports = { devServer: { proxy: "http://localhost:3000" } };'
  js_at "js-91 a double-quoted Next rewrites destination on localhost fires, as on main" next.config.js:1 next.config.js "module.exports = { async rewrites() { return [{ source: '/api/:p*', destination: \"http://localhost:3000/:p*\" }]; } };"
  js_at "js-92 a single-quoted Vite server.proxy target is not read, as on main" 0 vite.config.ts "export default { server: { proxy: { '/api': { target: 'http://localhost:8080' } } } };"
  js_at "js-127 a Vite server.host localhost stays silent" 0 vite.config.ts "export default defineConfig({ server: { host: 'localhost', origin: 'http://localhost:5173', hmr: { host: 'localhost' } }, preview: { host: 'localhost' } });"
  js_at "js-128 a vitest jsdom url localhost in a vite config stays silent" 0 vite.config.ts "export default defineConfig({ test: { environment: 'jsdom', environmentOptions: { jsdom: { url: 'http://localhost' } } } });"
  js_at "js-129 a double-quoted Vite define staging host fires beside a server block, as on main" vite.config.ts:1 vite.config.ts "export default defineConfig({ server: { host: 'localhost' }, define: { server: JSON.stringify(\"https://staging.acme.io\") } });"
  js_at "js-130 a double-quoted host under a computed define key fires, as on main" vite.config.ts:1 vite.config.ts "export default { ['define']: { server: JSON.stringify(\"https://staging.acme.io\") } };"
  js_at "js-131 a double-quoted host in a helper object passed to define fires, as on main" vite.config.ts:1 vite.config.ts "const backend = { server: \"https://staging.acme.io\" };
export default { define: { __BACKEND__: JSON.stringify(backend) } };"
  js_at "js-132 a Vite server.host localhost in a defineConfig arrow stays silent" 0 vite.config.ts "export default defineConfig(({ mode }) => ({ server: { host: 'localhost' } }));"
  # #2505. Double-quoted dev server options on the config object are read by Babel too, so they stay silent as well.
  js_at "js-265 a double-quoted Vite server and preview host stays silent" 0 vite.config.js 'export default { server: { host: "127.0.0.1", cors: { origin: ["http://localhost:5173"] } }, preview: { host: "localhost" } };'
  js_at "js-266 a double-quoted proxy target under a defineConfig server stays silent" 0 vite.config.ts 'export default defineConfig({ server: { proxy: { "/api": "http://localhost:3000" } } });'
  js_at "js-267 a double-quoted server block in a config function body stays silent" 0 vite.config.ts 'export default defineConfig(({ mode }) => { return { server: { host: "localhost" } }; });'
  js_at "js-268 a double-quoted webpack devServer host still fires, as on main" webpack.config.js:1 webpack.config.js 'module.exports = { devServer: { host: "localhost", port: 8080 } };'
  js_at "js-269 a double-quoted localhost beside the server block still fires" vite.config.ts:1 vite.config.ts 'export default defineConfig({ server: { host: "localhost" }, base: "http://localhost:8080/" });'
  js_at "js-270 a server key inside define still fires" vite.config.ts:1 vite.config.ts 'export default { define: { server: JSON.stringify("http://localhost:8080") } };'
  js_at "js-271 a server key in an object that is not the config still fires" vite.config.ts:1 vite.config.ts 'const hosts = { server: "http://localhost:8080" }; export default { define: { H: JSON.stringify(hosts) } };'
  js_at "js-272 a host read from an imported object in a Vite define fires, as on main" vite.config.ts:2 vite.config.ts 'import staging from "./env.json";
export default { define: { API: JSON.stringify("https://" + staging.host + "/v1") } };'
  js_at "js-273 the same define beside a server block fires" vite.config.ts:2 vite.config.ts 'import staging from "./env.json";
export default { server: { host: "localhost" }, define: { API: JSON.stringify("https://" + staging.host + "/v1") } };'
  js_at "js-274 a quoted host in JSX text beside a server block fires" vite.config.js:1 vite.config.js 'export default { server: { port: 1 }, define: { A: r(<a>"https://staging.acme.io"</a>) } };'
  js_at "js-275 a quoted host in a regex beside a server block fires" vite.config.js:1 vite.config.js 'export default { server: { port: 1 }, define: { A: /"https:..staging.acme.io"/.source } };'
  js_at "js-276 a host assigned under server and reused in define fires" vite.config.ts:1 vite.config.ts 'let H; export default { server: { host: H = "http://localhost:3000" }, define: { API: JSON.stringify(H) } };'
  js_at "js-277 a counter changed under server keeps the grep" vite.config.ts:1 vite.config.ts 'let n = 1; export default { server: { host: "localhost", port: n++ }, define: { N: n } };'
  js_at "js-278 a config held in a variable and read back fires" vite.config.ts:1 vite.config.ts 'const c = defineConfig({ server: { proxy: { "/api": "https://staging.acme.io" } } }); c.define = { API: JSON.stringify(c.server.proxy["/api"]) }; export default c;'
  js_at "js-279 a server host read back from module.exports fires" vite.config.js:1 vite.config.js 'module.exports = { server: { host: "localhost" } }; module.exports.define = { A: JSON.stringify(module.exports.server.host) };'
  js_at "js-280 a single-quoted define host beside a double-quoted server host fires, as on main" vite.config.ts:1 vite.config.ts "export default { server: { host: \"localhost\" }, define: { A: JSON.stringify('https://staging.acme.io') } };"
  js_at "js-281 a template define host beside a server block fires" vite.config.ts:1 vite.config.ts 'export default { server: { host: "localhost" }, define: { A: `"https://staging.acme.io"` } };'
  js_at "js-282 a server key in a webpack config fires, as on main" webpack.config.js:1 webpack.config.js 'module.exports = { server: { host: "localhost" } };'
  js_at "js-283 a server key passed to a call other than defineConfig fires" vite.config.js:1 vite.config.js 'export default foo({ server: { host: "localhost" } });'
  js_at "js-284 a server key on a named export fires" vite.config.js:1 vite.config.js 'exports.x = { server: { host: "localhost" } };'
  js_at "js-285 a computed server key fires" vite.config.js:1 vite.config.js 'export default { [server]: { host: "localhost" } };'
  js_at "js-286 a double-quoted server host in module.exports stays silent" 0 vite.config.js 'module.exports = { server: { host: "localhost" } };'
  js_at "js-287 a double-quoted server host in a defineConfig arrow stays silent" 0 vite.config.ts 'export default defineConfig(() => ({ server: { host: "localhost" } }));'
  js_at "js-288 a quoted server key stays silent" 0 vite.config.js 'export default { "server": { host: "localhost" } };'
  js_at "js-289 a server getter stays silent" 0 vite.config.js 'export default { get server() { return { host: "localhost" }; } };'
  js_at "js-290 a host in a comment beside a server block stays silent" 0 vite.config.ts 'export default { server: { host: "localhost" } }; // was "https://staging.acme.io"'
  # A config too deep to walk keeps the grep for itself and never drops the rows of the other files.
  D="$(mk_js z.ts "export const a = 'https://staging.acme.io';")"
  awk 'BEGIN { printf "export default { server: { x: \"a\""; for (i = 0; i < 5000; i++) printf "+\"a\""; print " } };" }' > "$D/vite.config.js"
  OUT="$(bash "$GUARD" "$D" 2>&1)"; rm -rf "$D"
  sh_at src/z.ts:1 && ok "js-291 a very deep Vite config never hides a host in another file" || bad "js-291 a very deep Vite config never hides a host in another file"
  js_at "js-292 a server host read back with brackets fires" vite.config.js:1 vite.config.js 'module.exports = { server: { host: "localhost" } }; const c = module.exports; c.define = { A: JSON.stringify(c["server"].host) };'
  js_at "js-293 a preview host read back with single-quoted brackets fires" vite.config.js:1 vite.config.js "module.exports = { preview: { host: \"localhost\" } }; const c = module.exports; c.define = { A: JSON.stringify(c['preview'].host) };"
  VC='export default { server: { proxy: { "/api": "https://staging.acme.io" } }, plugins: [{ name: "x", '
  js_at "js-294 a proxy host a plugin takes from the config by destructuring fires" vite.config.ts:1 vite.config.ts "$VC"'config({ server }) { return { define: { API: JSON.stringify(server.proxy["/api"]) } }; } }] };'
  VC='module.exports = { server: { host: "https://staging.acme.io" } }; '
  js_at "js-295 a server host destructured from module.exports fires" vite.config.js:1 vite.config.js "$VC"'const { server: s } = module.exports; module.exports.define = { A: JSON.stringify(s.host) };'
  js_at "js-296 module.exports written out as a whole fires" vite.config.js:1 vite.config.js "$VC"'module.exports.define = { A: JSON.stringify(Object.values(module.exports)) };'
  js_at "js-297 a Vite config that does not parse fires" vite.config.js:1 vite.config.js 'export default { server: { host: "localhost" } ; };'
  js_at "js-133 a Vite server.host localhost in an exported const stays silent" 0 vite.config.ts "const config = { server: { host: 'localhost' } };
export default config;"
  js_at "js-134 a double-quoted host under a proxy key in a Vite define fires, as on main" vite.config.ts:1 vite.config.ts "export default defineConfig({ define: { proxy: JSON.stringify(\"https://staging.acme.io\") } });"
  js_at "js-135 a double-quoted host passed to DefinePlugin fires, as on main" webpack.config.js:1 webpack.config.js "module.exports = { plugins: [new webpack.DefinePlugin({ devServer: JSON.stringify(\"https://staging.acme.io\") })] };"
  js_at "js-136 a devServer in an array of configs stays silent" 0 vue.config.js "module.exports = [{ devServer: { proxy: 'http://localhost:8080' } }];"
  js_case "js-137 an import = require() of a staging URL fires" src/api.ts:1 api.ts "import api = require('https://staging.acme.io/api.js');"
  js_case "js-138 a backend call compared with location.hostname still fires" src/a.js:1 a.js "export const ok = location.hostname === await fetch('http://localhost:3000/host').then((r) => r.text());"
  js_case "js-139 a staging URL wrapped in as const still fires" src/api.ts:1 api.ts "export const api = 'https://staging.acme.io' as const;"
  js_at "js-140 a double-quoted top-level Nuxt proxy destination fires, as on main" nuxt.config.js:1 nuxt.config.js "export default { axios: { proxy: true }, proxy: { '/api/': \"https://staging.acme.io\" } };"
  js_at "js-141 a single-quoted devServer in a build config is not read, as on main" 0 vue.config.js "const config = { devServer: { proxy: 'http://localhost:3000' } };
module.exports = () => config;"
  js_at "js-142 a devServer in a conditional return stays silent" 0 webpack.config.js "module.exports = (env) => { if (env.prod) { return { mode: 'production' }; } return { devServer: { proxy: 'http://localhost:3000' } }; };"
  js_at "js-143 a devServer returned by a function declaration stays silent" 0 webpack.config.js "function config() { return { devServer: { proxy: 'http://localhost:3000' } }; }
module.exports = config;"
  js_case "js-144 a staging URL in a runtime enum fires" src/api.ts:1 api.ts "enum Api { URL = 'https://staging.acme.io' }
fetch(Api.URL);"
  js_at "js-145 a devServer in defineNuxtConfig stays silent" 0 nuxt.config.ts "export default defineNuxtConfig({ devServer: { url: 'http://localhost:3000' } });"
  js_at "js-147 a dev-only webpack config name stays silent" 0 webpack.config.dev.js "module.exports = { devtool: 'eval', output: { publicPath: 'https://staging.acme.io/' } };"
  js_at "js-148 a dev-only webpack.development.config name stays silent" 0 webpack.development.config.js "module.exports = { output: { publicPath: 'https://staging.acme.io/' } };"
  js_at "js-149 a devServer in craco.config.js stays silent" 0 craco.config.js "module.exports = { devServer: { proxy: { '/api': 'https://staging.acme.io' } } };"
  js_at "js-150 a Vite server passed by name stays silent" 0 vite.config.js "const server = { proxy: { '/api': 'https://staging.acme.io' } };
export default defineConfig({ server });"
  js_at "js-151 a devServer proxy passed by name stays silent" 0 webpack.config.js "const proxy = { '/api': 'https://staging.acme.io' };
module.exports = { devServer: { proxy } };"
  js_at "js-152 config.devServer set by assignment stays silent" 0 webpack.config.js "const config = { mode: 'production' };
config.devServer = { proxy: { '/api': 'https://staging.acme.io' } };
module.exports = config;"
  js_at "js-153 a double-quoted value shared by devServer and the shipped config fires, as on main" vite.config.js:1 vite.config.js "const API = \"https://staging.acme.io\";
export default defineConfig({ server: { proxy: { '/a': API } }, define: { BASE: API } });"
  js_at "js-154 a single-quoted host in a build config is not read, as on main" 0 next.config.js "module.exports = { env: { API: 'https://staging.acme.io' } };"
  # A parser inside the scanned tree is never trusted, even while a multi-app scan is on one of its apps.
  D="$(mktemp -d)"; NOGLOBAL="$(mktemp -d)"; printf '#!/bin/sh\necho /nonexistent\n' > "$NOGLOBAL/npm"; chmod +x "$NOGLOBAL/npm"
  for a in one two; do mkdir -p "$D/apps/$a/ios/App" "$D/apps/$a/android" "$D/apps/$a/src"; printf '<plist/>' > "$D/apps/$a/ios/App/Info.plist"
    printf '{"name":"%s","dependencies":{"react-native":"0.80.0"}}\n' "$a" > "$D/apps/$a/package.json"
    printf "export const api = \"https://staging.acme.io\";\n" > "$D/apps/$a/src/api.ts"; done
  plant_parser "$D"
  OUT="$(BABEL_PARSER_DIR="$D/node_modules/@babel/parser" PATH="$NOGLOBAL:$PATH" bash "$GUARD" "$D" 2>&1)"
  [ ! -e "$D/node_modules/@babel/parser/MARKER" ] && ok "js-146 a parser at the scan root is refused for every app of a multi-app scan" || bad "js-146 a parser at the scan root is refused for every app of a multi-app scan"
  rm -rf "$D" "$NOGLOBAL"
  # A parser planted in a linked app folder outside the scan root is refused too.
  D="$(mktemp -d)"; X="$(mktemp -d)"; NOGLOBAL="$(mktemp -d)"; printf '#!/bin/sh\necho /nonexistent\n' > "$NOGLOBAL/npm"; chmod +x "$NOGLOBAL/npm"
  mkdir -p "$D/apps/web" "$X/ios/App" "$X/src"; printf '{"name":"root","workspaces":["apps/*"]}\n' > "$D/package.json"
  printf '<html></html>\n' > "$D/apps/web/index.html"; printf '{"name":"web"}\n' > "$D/apps/web/package.json"
  printf '<plist/>' > "$X/ios/App/Info.plist"; printf '{"name":"mobile","dependencies":{"react-native":"0.80.0"}}\n' > "$X/package.json"
  printf "export const api = 'https://staging.acme.io';\n" > "$X/src/api.ts"
  plant_parser "$X"; ln -s "$X" "$D/apps/mobile"
  OUT="$(BABEL_PARSER_DIR="$X/node_modules/@babel/parser" PATH="$NOGLOBAL:$PATH" bash "$GUARD" "$D" 2>&1)"
  [ ! -e "$X/node_modules/@babel/parser/MARKER" ] && ok "js-155 a parser in a linked app folder outside the scan root is refused" || bad "js-155 a parser in a linked app folder outside the scan root is refused"
  rm -rf "$D" "$X" "$NOGLOBAL"
  # A parser in a sibling app's linked folder is refused while the other app is scanned, by both lookups.
  for how in dir global; do
    D="$(mktemp -d)"; X="$(mktemp -d)"; NOGLOBAL="$(mktemp -d)"
    mkdir -p "$D/apps/one/ios/App" "$D/apps/one/src" "$X/ios/App" "$X/src"; printf '{"name":"root","workspaces":["apps/*"]}\n' > "$D/package.json"
    for a in "$D/apps/one" "$X"; do printf '<plist/>' > "$a/ios/App/Info.plist"; printf '{"name":"m","dependencies":{"react-native":"0.80.0"}}\n' > "$a/package.json"
      printf "export const api = 'https://staging.acme.io';\n" > "$a/src/api.ts"; done
    plant_parser "$X"; ln -s "$X" "$D/apps/mobile"
    if [ "$how" = dir ]; then printf '#!/bin/sh\necho /nonexistent\n' > "$NOGLOBAL/npm"; else printf '#!/bin/sh\necho "%s/node_modules"\n' "$X" > "$NOGLOBAL/npm"; fi
    chmod +x "$NOGLOBAL/npm"
    if [ "$how" = dir ]; then OUT="$(BABEL_PARSER_DIR="$X/node_modules/@babel/parser" PATH="$NOGLOBAL:$PATH" bash "$GUARD" "$D" 2>&1)"; else OUT="$(PATH="$NOGLOBAL:$PATH" bash "$GUARD" "$D" 2>&1)"; fi
    [ ! -e "$X/node_modules/@babel/parser/MARKER" ] && ok "js-156 a parser in a sibling app's linked folder is refused ($how)" || bad "js-156 a parser in a sibling app's linked folder is refused ($how)"
    rm -rf "$D" "$X" "$NOGLOBAL"
  done
  js_at "js-93 a single-quoted host in a jest.config.js inside app source stays silent" 0 src/config/jest.config.js "module.exports = { testURL: 'http://localhost:3000' };"
  js_at "js-94 a single-quoted host in a root jest.config.js stays silent" 0 jest.config.js "module.exports = { testURL: 'http://localhost:3000' };"
  js_at "js-95 a single-quoted host in an msw handler under src/mocks stays silent" 0 src/mocks/handlers.ts "export const h = rest.get('http://localhost:3000/user', r);"
  js_at "js-96 a single-quoted host in setupJest.ts stays silent" 0 src/setupJest.ts "global.API = 'http://localhost:3000';"
  # A localhost that is not a backend. a hostname check, a Capacitor or Ionic origin, a dev-only branch.
  js_case "js-97 a localhost compared with location.hostname stays silent" 0 a.js "export const dev = location.hostname === 'localhost';"
  js_case "js-98 a double-quoted localhost compared with hostname stays silent" 0 a.js 'export const dev = "localhost" == window.location.hostname;'
  js_case "js-99 hostname.includes localhost stays silent" 0 a.js "export const dev = url.hostname.includes('localhost');"
  js_case "js-100 a capacitor://localhost origin stays silent" 0 a.js "export const origins = ['capacitor://localhost', \"ionic://localhost\"];"
  js_case "js-101 a localhost in the true branch of __DEV__ stays silent" 0 a.js "export const api = __DEV__ ? 'http://localhost:3000' : 'https://api.acme.io';"
  js_case "js-102 a localhost under NODE_ENV development stays silent" 0 a.js "let api = 'https://api.acme.io';
if (process.env.NODE_ENV === 'development') { api = \"http://localhost:3000\"; }"
  js_case "js-103 a localhost axios baseURL outside a dev guard fires" src/a.js:1 a.js "export const client = axios.create({ baseURL: 'http://localhost:3000' });"
  js_case "js-104 a localhost in the false branch of __DEV__ fires" src/a.js:1 a.js "export const api = __DEV__ ? 'https://api.acme.io' : 'http://localhost:3000';"
  js_case "js-105 a single-quoted staging host in the true branch of __DEV__ is read as main reads it" 0 a.js "export const api = __DEV__ ? 'https://staging.acme.io' : 'https://api.acme.io';"
  js_case "js-157 a double-quoted staging host in a __DEV__ block fires, as on main" src/a.js:1 a.js "if (__DEV__) { fetch(\"https://staging.acme.io\"); }"
  js_case "js-158 a single-quoted staging host in a __DEV__ block is read as main reads it" 0 a.js "if (__DEV__) { fetch('https://staging.acme.io'); }"
  js_case "js-159 a RequireJS text plugin URL fires" src/a.js:1 a.js "require(['text!https://staging.acme.io/template.html'], render);"
  js_case "js-160 an AMD define dependency path stays silent" 0 a.js "define(['./staging.config'], function (cfg) { return cfg; });"
  js_case "js-161 a named AMD define dependency path stays silent" 0 a.js "define('app', ['./staging.config'], function (cfg) { return cfg; });"
  js_case "js-162 a staging URL in a define options object fires" src/a.js:1 a.js "define({ api: 'https://staging.acme.io' });"
  js_case "js-163 a localhost under NODE_ENV not production stays silent" 0 a.js "export const api = process.env.NODE_ENV !== 'production' ? 'http://localhost:3000' : 'https://api.acme.io';"
  js_case "js-164 a localhost in an if NODE_ENV not production block stays silent" 0 a.js "let api = 'https://api.acme.io';
if (process.env.NODE_ENV !== 'production') { api = 'http://localhost:3000'; }"
  js_case "js-165 a localhost in the false branch of NODE_ENV production stays silent" 0 a.js "export const api = process.env.NODE_ENV === 'production' ? 'https://api.acme.io' : 'http://localhost:3000';"
  js_case "js-166 a localhost under import.meta.env.DEV stays silent" 0 a.ts "export const api = import.meta.env.DEV ? 'http://localhost:3000' : 'https://api.acme.io';"
  js_case "js-167 a localhost under import.meta.env.MODE development fires, a mode is not a dev build" src/a.ts:1 a.ts "export const api = import.meta.env.MODE === 'development' ? 'http://localhost:3000' : 'https://api.acme.io';"
  js_case "js-168 a localhost after __DEV__ && stays silent" 0 a.ts "export const api = __DEV__ && 'http://localhost:8081';"
  js_case "js-169 a localhost under a const bound to __DEV__ stays silent" 0 a.ts "const isDev = __DEV__;
export const api = isDev ? 'http://localhost:3000' : 'https://api.acme.io';"
  js_case "js-169b the same dev const in double quotes stays silent" 0 a.ts 'const isDev = __DEV__;
export const api = isDev ? "http://localhost:3000" : "https://api.acme.io";'
  js_at "js-170 a localhost in a root mocks folder stays silent" 0 mocks/handlers.ts "export const h = http.get('http://localhost:3000/user', r);"
  js_at "js-171 a localhost in a root scripts folder stays silent" 0 scripts/mock-server.js "const port = 4000;
app.listen(port, () => console.log(\`Mock API at http://localhost:\${port}\`));"
  js_case "js-172 a localhost in the production branch of NODE_ENV not production fires" src/a.js:1 a.js "export const api = process.env.NODE_ENV !== 'production' ? 'https://api.acme.io' : 'http://localhost:3000';"
  js_case "js-173 a localhost under a let bound to __DEV__ fires" src/a.ts:2 a.ts "let isDev = __DEV__;
export const api = isDev ? 'http://localhost:3000' : 'https://api.acme.io';"
  js_case "js-174 a dev alias shadowed by a parameter is not trusted" src/a.ts:2 a.ts "const isDev = __DEV__;
export function api(isDev) { return isDev ? 'http://localhost:3000' : 'https://api.acme.io'; }"
  js_case "js-175 a localhost after __DEV__ || fires" src/a.ts:1 a.ts "export const api = __DEV__ || 'http://localhost:8081';"
  js_case "js-176 a localhost under import.meta.env.PROD fires" src/a.ts:1 a.ts "export const api = import.meta.env.PROD ? 'http://localhost:3000' : 'https://api.acme.io';"
  js_at "js-177 a localhost in src/scripts still fires" src/scripts/api.js:1 src/scripts/api.js "export const api = 'http://localhost:3000';"
  js_case "js-178 a dev alias shadowed by a destructured parameter is not trusted" src/a.ts:2 a.ts "const isDev = __DEV__;
export function api({ isDev }) { if (isDev) fetch('http://localhost:3000'); }"
  js_case "js-179 a dev alias shadowed by a catch parameter is not trusted" src/a.ts:2 a.ts "const isDev = __DEV__;
try { run(); } catch (isDev) { fetch(isDev ? 'http://localhost:3000' : 'https://api.acme.io'); }"
  js_case "js-180 a decorator on a declare field is read" src/a.ts:1 a.ts "class C { @backend('http://localhost:3000') declare x: string; }"
  js_case "js-181 a localhost under __DEV__ && another test stays silent" 0 a.ts "if (__DEV__ && enabled) { fetch('http://localhost:3000'); }"
  js_case "js-182 a localhost under __DEV__ || another test fires" src/a.ts:1 a.ts "if (__DEV__ || enabled) { fetch('http://localhost:3000'); }"
  js_case "js-183 a TypeScript import-equals path stays silent" 0 a.ts "import cfg = require('./staging.config');"
  js_case "js-184 a localhost in the false branch of import.meta.env.PROD stays silent" 0 a.ts "export const api = import.meta.env.PROD ? 'https://api.acme.io' : 'http://localhost:3000';"
  # A parser in a linked app folder is refused when the scan path is relative too.
  D="$(mktemp -d)"; X="$(mktemp -d)"; NOGLOBAL="$(mktemp -d)"; printf '#!/bin/sh\necho /nonexistent\n' > "$NOGLOBAL/npm"; chmod +x "$NOGLOBAL/npm"
  mkdir -p "$D/proj/apps/web" "$X/ios/App" "$X/src"; printf '{"name":"root","workspaces":["apps/*"]}\n' > "$D/proj/package.json"
  printf '<html></html>\n' > "$D/proj/apps/web/index.html"; printf '{"name":"web"}\n' > "$D/proj/apps/web/package.json"
  printf "export const api = 'https://api.acme.io';\n" > "$D/proj/apps/web/a.ts"
  printf '<plist/>' > "$X/ios/App/Info.plist"; printf '{"name":"mobile","dependencies":{"react-native":"0.80.0"}}\n' > "$X/package.json"
  printf "export const api = 'https://staging.acme.io';\n" > "$X/src/api.ts"
  plant_parser "$X"; ln -s "$X" "$D/proj/apps/mobile"
  OUT="$(cd "$D" && BABEL_PARSER_DIR="$X/node_modules/@babel/parser" PATH="$NOGLOBAL:$PATH" bash "$GUARD" proj 2>&1)"
  [ ! -e "$X/node_modules/@babel/parser/MARKER" ] && ok "js-185 a linked app parser is refused for a relative scan path" || bad "js-185 a linked app parser is refused for a relative scan path"
  rm -rf "$D" "$X" "$NOGLOBAL"
  # Nx keeps a project.json beside an app's vite config, so the config reads as a build config.
  D="$(mk_js a.ts 'export const ok = 1;')"; mkdir -p "$D/apps/mobile"; printf '{"name":"mobile"}\n' > "$D/apps/mobile/project.json"
  printf "export default { server: { proxy: { '/api': 'http://localhost:3000' } } };\n" > "$D/apps/mobile/vite.config.ts"
  OUT="$(bash "$GUARD" "$D" 2>&1)"; ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-186 an Nx app's vite config proxy stays silent" || bad "js-186 an Nx app's vite config proxy stays silent"
  rm -rf "$D"
  # The Ignite Reactotron config and the RN Storybook v9 folder never ship.
  for F in app/devtools/ReactotronConfig.ts .rnstorybook/index.ts; do
    D="$(mk_js a.ts 'export const ok = 1;')"; mkdir -p "$D/$(dirname "$F")"; printf "Reactotron.configure({ host: 'localhost', url: 'http://localhost:7007' });\n" > "$D/$F"
    OUT="$(bash "$GUARD" "$D" 2>&1)"; ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-187 $F stays silent" || bad "js-187 $F stays silent"
    rm -rf "$D"
  done
  js_case "js-188 a localhost after !__DEV__ || stays silent" 0 a.ts "!__DEV__ || connect('http://localhost:8081');"
  js_case "js-188b the same guard in double quotes stays silent" 0 a.ts '!__DEV__ || connect("http://localhost:8081");'
  js_case "js-189 a localhost in the false branch of an env PROD test stays silent" 0 a.ts "export const api = import.meta.env.PROD ? 'https://api.acme.io' : 'http://localhost:3000';"
  js_case "js-190 a declare const emits nothing and stays silent" 0 a.ts "declare const BASE = 'https://staging.acme.io';"
  js_case "js-191 a define value after the deps fires" src/a.ts:1 a.ts "define('cfg', [], 'staging.acme.io');"
  js_case "js-192 a bare host passed to new URL with a module base fires" src/a.ts:1 a.ts "export const u = new URL('localhost', import.meta.url);"
  # Looking up the global parser leaves no npm log file in the home folder.
  D="$(mk_js a.ts 'export const ok = 1;')"; H="$(mktemp -d)"
  OUT="$(HOME="$H" BABEL_PARSER_DIR='' bash "$GUARD" "$D" 2>&1)"
  [ -z "$(find "$H" -type f 2>/dev/null | grep _logs)" ] && ok "js-193 the global parser lookup writes no npm log" || bad "js-193 the global parser lookup writes no npm log"
  rm -rf "$D" "$H"
  js_case "js-194 a define value with no deps fires" src/a.ts:1 a.ts "define('apiHost', 'localhost');"
  js_case "js-195 __DEV__ === true is a dev test" 0 a.ts 'if (__DEV__ === true) { fetch("http://localhost:3000"); }'
  js_case "js-196 PROD === false is a dev test" 0 a.ts 'if (import.meta.env.PROD === false) { fetch("http://localhost:3000"); }'
  js_case "js-197 __DEV__ !== false is a dev test" 0 a.ts 'if (__DEV__ !== false) { fetch("http://localhost:3000"); }'
  js_case "js-198 __DEV__ === false is not a dev test" src/a.ts:1 a.ts "if (__DEV__ === false) { fetch('http://localhost:3000'); }"
  js_case "js-199 a __DEV__ the app binds itself is not the dev flag" src/a.ts:1 a.ts "function send(__DEV__ = true) { if (__DEV__) fetch('http://localhost:3000'); } send();"
  js_case "js-200 a single-quoted 127.0.0.1 fires" src/a.ts:1 a.ts "export const api = 'http://127.0.0.1:3000';"
  js_case "js-201 a 127.0.0.1 under __DEV__ stays silent" 0 a.ts "export const api = __DEV__ ? 'http://127.0.0.1:3000' : 'https://api.acme.io';"
  js_case "js-202 a double-quoted 127.0.0.1 under __DEV__ stays silent" 0 a.ts 'export const api = __DEV__ ? "http://127.0.0.1:3000" : "https://api.acme.io";'
  js_case "js-203 a one-argument define value fires" src/a.ts:1 a.ts "define('localhost');"
  # A name a method, constructor or destructured parameter binds is the caller's value, never the file's dev flag.
  js_case "js-204 a method parameter named like a dev alias fires" src/api.js:3 api.js 'const isDev = __DEV__;
export const api = {
  base(isDev) { return isDev ? "http://localhost:3000" : "https://api.acme.io"; },
};'
  js_case "js-205 a constructor parameter named like a dev alias fires" src/api.js:3 api.js 'const isDev = __DEV__;
export class Api {
  constructor(isDev) { this.base = isDev ? "http://localhost:3000" : "https://api.acme.io"; }
}'
  js_case "js-206 a destructured method parameter named like a dev alias fires" src/api.js:3 api.js 'const isDev = process.env.NODE_ENV === "development";
export const a = {
  start({ isDev }) { if (isDev) return fetch("http://localhost:8080/api"); },
};'
  js_case "js-207 a TS parameter property named like a dev alias fires" src/api.ts:3 api.ts "const isDev = __DEV__;
export class Api {
  constructor(public isDev = false) { if (isDev) fetch('http://localhost:3000'); }
}"
  js_case "js-208 a dev alias shadowed by array destructuring fires" src/a.js:2 a.js 'const isDev = __DEV__;
function f() { const [isDev] = [true]; return isDev ? "http://localhost:3000" : "x"; }'
  js_case "js-209 a dev alias shadowed by a nested function fires" src/a.js:2 a.js 'const isDev = __DEV__;
function g() { function isDev() { return true; } return isDev ? "http://localhost:3000" : "x"; }'
  js_case "js-210 a dev alias shadowed by an import fires" src/a.js:3 a.js 'import { isDev } from "./flags";
function f() { const isDev = __DEV__; return isDev; }
export const api = isDev ? "http://localhost:3000" : "https://api.acme.io";'
  js_case "js-211 true === __DEV__ is a dev test" 0 a.ts 'export const api = (true === __DEV__) ? "http://localhost:3000" : "https://api.acme.io";'
  js_case "js-212 a NODE_ENV test written right to left is a dev test" 0 a.ts 'export const api = "development" === process.env.NODE_ENV ? "http://localhost:3000" : "https://api.acme.io";'
  js_case "js-213 a destructured hostname compared with localhost stays silent" 0 a.ts 'const { hostname } = window.location;
export const local = hostname === "localhost";'
  js_case "js-214 a hostname compared with a template localhost stays silent" 0 a.ts 'export const local = window.location.hostname === `localhost`;'
  js_case "js-215 a hostname compared with a list holding localhost stays silent" 0 a.ts 'export const local = window.location.hostname == ["localhost"];'
  js_case "js-216 a TS parameter property default fires" src/api.ts:1 api.ts "export class Api { constructor(private base = 'http://localhost:3000') {} }"
  js_case "js-217 an import type source stays silent" 0 api.ts 'import type { Api } from "http://localhost:3000/types.js";
export const n = 1;'
  js_case "js-218 an export type source stays silent" 0 api.ts 'export type { Api } from "http://localhost:3000/types.js";'
  js_case "js-219 a Flow declare module stays silent" 0 api.js '// @flow
declare module "staging.acme.io" { declare module.exports: any; }
export const n = 1;'
  js_case "js-220 a require of a plain template file name stays silent" 0 a.js 'export default require(`staging.config.js`);'
  js_case "js-221 a template piece inside path.join stays silent" 0 a.js 'const env = "dev";
export default require(path.join(__dirname, `${env}.staging.js`));'
  js_case "js-222 __dirname plus a file stays silent" 0 a.js 'export default require(__dirname + "/staging.cfg");'
  js_case "js-223 a path with an http: piece fires" src/a.js:1 a.js "export default require(base + '/http:/staging.x.js');"
  js_case "js-224 a define list after the deps fires" src/a.js:1 a.js "define('cfg', ['./dep'], ['staging.acme.io']);"
  js_case "js-225 a file inside path.resolve stays silent" 0 a.js 'export default require(path.resolve(__dirname, "./staging.config.js"));'
  js_case "js-226 an import.meta.glob list stays silent" 0 a.ts 'export const m = import.meta.glob(["./env/staging.web.ts", "./env/prod.web.ts"]);'
  js_case "js-227 a worker file name passed to new URL stays silent" 0 a.ts 'export const w = new URL("staging.worker.js", import.meta.url);'
  js_case "js-228 a string written as a JSX child stays silent" 0 App.tsx 'export const A = () => <Text>{"Open http://localhost:3000"}</Text>;'
  js_case "js-229 a built string as a JSX child fires" src/App.tsx:1 App.tsx "export const A = () => <Text>{'http://localhost:3000' + path}</Text>;"
  js_case "js-236 a URL written as a JSX child fires, a component can fetch its children" src/App.tsx:2 App.tsx 'function Request({ children }) { fetch(children); return null; }
export const App = () => <Request>{"http://localhost:3000"}</Request>;'
  js_case "js-237 a dev alias shadowed by an enum fires" src/api.ts:4 api.ts 'const isDev = __DEV__;
function send() {
  enum isDev { Enabled }
  if (isDev) fetch("http://localhost:3000");
}'
  js_case "js-238 a NODE_ENV test on a process the file binds fires" src/api.js:2 api.js 'export function send(process = { env: { NODE_ENV: "development" } }) {
  if (process.env.NODE_ENV === "development") fetch("http://localhost:3000");
}'
  js_case "js-239 an accessibility hint that quotes a host stays silent" 0 Help.tsx 'export const Help = () => <Text accessibilityHint="Open http://localhost:3000 in your browser">Local setup</Text>;'
  js_case "js-239b an accessibility hint in braces that quotes a host stays silent" 0 Help.tsx 'export const Help = () => <Text accessibilityHint={"Open http://localhost:3000 in your browser"}>Local setup</Text>;'
  js_case "js-239c a bare host in an accessibility hint still fires" src/Help.tsx:1 Help.tsx 'export const Help = () => <Text accessibilityHint="staging.acme.io">x</Text>;'
  js_case "js-240 a URL in a JSX title attribute still fires" src/A.tsx:1 A.tsx 'export const A = () => <Link title="http://localhost:3000" />;'
  js_case "js-241 double-quoted text in another JSX attribute still fires" src/A.tsx:1 A.tsx 'export const A = () => <Text accessibilityHint="x" data-cmd="open http://localhost:3000" />;'
  js_case "js-242 a dev alias shadowed by an import-equals alias fires" src/api.ts:5 api.ts 'const isDev = __DEV__;
namespace Flags { export const Enabled = true; }
namespace Client {
  import isDev = Flags.Enabled;
  export function send() { if (isDev) fetch("http://localhost:3000"); }
}'
  js_case "js-243 a NODE_ENV test on an imported-equals process fires" src/api.ts:2 api.ts 'import process = require("./runtime");
if (process.env.NODE_ENV === "development") fetch("http://localhost:3000");'
  js_case "js-244 a bare host written as a JSX child fires, a component can build a URL from it" src/App.tsx:2 App.tsx 'function Request({ children }) { fetch("https://" + children); return null; }
export const App = () => <Request>{"staging.acme.io"}</Request>;'
  js_case "js-245 single-quoted help text that quotes a host stays silent" 0 Help.ts "import { Alert } from 'react-native';
export function showHelp() { Alert.alert('Local setup', 'Open http://localhost:3000 in your browser'); }"
  js_case "js-246 double-quoted help text that quotes a host fires, as on main" src/Help.ts:1 Help.ts 'export function showHelp() { Alert.alert("Local setup", "Open http://localhost:3000 in your browser"); }'
  js_case "js-247 a single-quoted host with a stray space still fires" src/a.ts:1 a.ts "export const api = ' staging.acme.io ';"
  js_case "js-248 a dev alias declared inside a function is not the file's flag" src/api.js:3 api.js 'function unused() { const isDev = __DEV__; return isDev; }
globalThis.isDev = true;
if (isDev) fetch("http://localhost:3000");'
  js_case "js-249 an exported top-level dev alias still counts" 0 api.js 'export const isDev = __DEV__;
export const api = isDev ? "http://localhost:3000" : "https://api.acme.io";'
  js_case "js-250 a require the file declares is not a module loader" src/api.js:2 api.js 'function require(host) { return fetch("https://" + host); }
require("staging.acme.io");'
  js_case "js-251 a define the file declares is not AMD" src/api.js:2 api.js 'const define = (h) => fetch(h);
define("staging.acme.io", []);'
  js_case "js-252 includes on a value named hostname is not a hostname check" src/api.js:2 api.js 'const hostname = { includes: (url) => fetch(url) };
hostname.includes("http://localhost:3000/api");'
  js_case "js-253 includes on location.hostname stays silent" 0 api.js 'export const local = window.location.hostname.includes("localhost");'
  js_case "js-254 a single-quoted staging storage key stays silent" 0 api.js "import AsyncStorage from '@react-native-async-storage/async-storage';
export async function loadDraft() { return AsyncStorage.getItem('staging.draft'); }"
  js_case "js-255 a single-quoted bare staging host fires" src/api.js:1 api.js "export const host = 'staging.acme.io';"
  js_case "js-256 a single-quoted ngrok host fires" src/api.js:1 api.js "export const host = 'abc.ngrok.io';"
  js_case "js-257 serialized config in single quotes still fires" src/api.js:1 api.js "const config = '{\"api\": \"http://localhost:3000\"}';
fetch(JSON.parse(config).api);"
  js_case "js-258 injected script in single quotes still fires" src/api.js:1 api.js "export const s = 'fetch(\"http://localhost:3000\"); true;';"
  js_case "js-259 a single-quoted log sentence naming a host stays silent" 0 api.js "console.warn('Could not reach staging.acme.io, retrying');"
  js_case "js-260 an app-defined hostname.includes still fires" src/api.js:2 api.js 'const transport = { hostname: { includes: (url) => fetch(url) } };
transport.hostname.includes("http://localhost:3000");'
  js_case "js-261 a single-quoted RegExp search pattern stays silent" 0 normalize.ts "export const normalizeHost = (host: string) => host.replace(new RegExp('localhost', 'g'), 'api.acme.io');"
  js_case "js-262 a single-quoted replace target stays silent" 0 normalize.ts "export const fix = (u: string) => u.replace('staging.acme.io', 'api.acme.io');"
  js_case "js-263 a double-quoted RegExp pattern is read as on main" src/normalize.ts:1 normalize.ts 'export const re = new RegExp("localhost");'
  js_case "js-264 a RegExp the file defines is not a search pattern" src/api.js:2 api.js "const RegExp = (u) => fetch(u);
RegExp('http://localhost:3000');"
  js_case "js-230 a proxy.conf in src stays silent" 0 proxy.conf.js "module.exports = { '/api': { target: 'http://localhost:3000', secure: false } };"
  D="$(mk_js api.ts "export const api = 'https://api.acme.io';")"; mkdir -p "$D/web"
  printf "module.exports = { '/api': { target: 'http://localhost:3000' } };\n" > "$D/web/proxy.conf.js"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  sh_at 'web/proxy.conf.js:1' && ok "js-231 a proxy.conf outside src still fires" || bad "js-231 a proxy.conf outside src still fires"
  rm -rf "$D"
  D="$(mk_js api.ts "export const api = 'https://api.acme.io';")"; mkdir -p "$D/packages/web"
  printf '{"name":"web"}\n' > "$D/packages/web/package.json"
  printf "module.exports = { devServer: { proxy: 'http://localhost:3000' } };\n" > "$D/packages/web/vite.config.js"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-232 a build config at a package root keeps the double-quoted read" || bad "js-232 a build config at a package root keeps the double-quoted read"
  rm -rf "$D"
  NOGLOBAL="$(mktemp -d)"; printf '#!/bin/sh\nexit 1\n' > "$NOGLOBAL/npm"; chmod +x "$NOGLOBAL/npm"
  D="$(mk_ship 'let api = "https://api.acme.io"')"
  OUT="$(BABEL_PARSER_DIR="" PATH="$NOGLOBAL:$PATH" bash "$GUARD" "$D" 2>&1)"
  ! rr_has 'Note. Single-quoted and template strings' && ok "js-233 with no parser a project with no JS files has no note" || bad "js-233 with no parser a project with no JS files has no note"
  rm -rf "$D"
  # A parser folder whose package.json names another package is refused, even when it would load.
  FAKE="$(mktemp -d)"; printf '{"name":"not-babel","main":"index.js"}\n' > "$FAKE/package.json"
  printf 'module.exports = require(%s);\n' "\"$BABEL_PARSER_DIR\"" > "$FAKE/index.js"
  D="$(mk_js api.ts "export const api = 'http://localhost:3000';")"
  OUT="$(BABEL_PARSER_DIR="$FAKE" PATH="$NOGLOBAL:$PATH" bash "$GUARD" "$D" 2>&1)"
  ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-234 a parser folder that is not @babel/parser is refused" || bad "js-234 a parser folder that is not @babel/parser is refused"
  OUT="$(PATH="$NOGLOBAL:$PATH" bash "$GUARD" "$D" 2>&1)"
  sh_at 'src/api.ts:1' && ok "js-235 BABEL_PARSER_DIR is used with no global parser" || bad "js-235 BABEL_PARSER_DIR is used with no global parser"
  rm -rf "$D" "$FAKE" "$NOGLOBAL"
  js_case "js-106 a capacitor origin with a staging path still fires" src/a.js:1 a.js "export const u = 'capacitor://localhost/https://staging.acme.io';"
  # #2423 round 3. More dev-only files read only for double quotes, as on main, and bare hosts that main fires on.
  for cfg in wdio.conf.js karma.conf.js proxy.conf.js webpack.dev.js webpack.local.js config/jest.config.js; do
    js_at "js-110 a single-quoted host in $cfg stays silent" 0 "$cfg" "module.exports = { url: 'http://localhost:4723' };"
    js_at "js-111 a double-quoted host in $cfg still fires, as on main" "$cfg:1" "$cfg" 'module.exports = { url: "http://localhost:4723" };'
  done
  js_at "js-112 a single-quoted target in src/setupProxy.js stays silent" 0 src/setupProxy.js "module.exports = (app) => app.use(proxy({ target: 'http://localhost:5000' }));"
  js_at "js-113 a double-quoted target in src/setupProxy.js still fires, as on main" src/setupProxy.js:1 src/setupProxy.js 'module.exports = (app) => app.use(proxy({ target: "http://localhost:5000" }));'
  js_at "js-114 a setupProxy.js outside src is read in full" lib/setupProxy.js:1 lib/setupProxy.js "module.exports = { target: 'http://localhost:5000' };"
  js_at "js-115 a proxy.conf.js inside app source is read in full" src/net/proxy.conf.js:1 src/net/proxy.conf.js "module.exports = { target: 'http://localhost:3000' };"
  for env in development dev local; do
    js_at "js-116 a single-quoted host in environment.$env.ts stays silent" 0 "src/environments/environment.$env.ts" "export const environment = { api: 'http://localhost:3000' };"
  done
  for env in prod production staging; do
    js_at "js-117 a single-quoted staging host in environment.$env.ts fires" "src/environments/environment.$env.ts:1" "src/environments/environment.$env.ts" "export const environment = { api: 'https://staging.acme.io' };"
  done
  NG_ENV="export const environment = { api: 'http://localhost:3000' };"
  D="$(mk_js api.ts "export const api = 'https://api.acme.io';")"; mkdir -p "$D/src/environments"
  printf '%s\n' "$NG_ENV" > "$D/src/environments/environment.ts"
  printf '{"projects":{"a":{"architect":{"build":{"configurations":{"production":{"fileReplacements":[{"replace":"src/environments/environment.ts","with":"src/environments/environment.prod.ts"}]}}}}}}}\n' > "$D/angular.json"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "js-118 environment.ts stays silent when production swaps it for environment.prod.ts" || bad "js-118 environment.ts stays silent when production swaps it for environment.prod.ts"
  printf '{"projects":{"a":{"architect":{"build":{"configurations":{"development":{"fileReplacements":[{"replace":"src/environments/environment.ts","with":"src/environments/environment.development.ts"}]}}}}}}}\n' > "$D/angular.json"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  sh_at 'src/environments/environment.ts:1' && ok "js-119 environment.ts fires when it is the production base" || bad "js-119 environment.ts fires when it is the production base"
  rm -f "$D/angular.json"; OUT="$(bash "$GUARD" "$D" 2>&1)"
  sh_at 'src/environments/environment.ts:1' && ok "js-120 environment.ts fires with no Angular config to say it is dev-only" || bad "js-120 environment.ts fires with no Angular config to say it is dev-only"
  rm -rf "$D"
  js_case "js-121 a bare single-quoted localhost host fires, as double quotes do on main" src/host.js:1 host.js "export const host = Platform.OS === 'android' ? '10.0.2.2' : 'localhost';"
  js_case "js-122 a bare double-quoted localhost host fires, as on main" src/host.js:1 host.js 'export const host = Platform.OS === "android" ? "10.0.2.2" : "localhost";'
  js_case "js-123 a single-quoted Reactotron host stays silent, the config never ships" 0 ReactotronConfig.js "Reactotron.configure({ host: 'localhost' }).connect();"
  js_case "js-123b a double-quoted Reactotron host fires, as on main" src/ReactotronConfig.js:1 ReactotronConfig.js 'Reactotron.configure({ host: "localhost" }).connect();'
  js_case "js-124 a double-quoted Reactotron localhost host fires, as on main" src/ReactotronConfig.js:1 ReactotronConfig.js 'Reactotron.configure({ host: "localhost" }).connect();'
  # The global parser lookup leaves no node-compile-cache behind (npm turns the cache on).
  CC_PFX="$(mktemp -d)"; mkdir -p "$CC_PFX/lib/node_modules/@babel"; ln -s "$BABEL_PARSER_DIR" "$CC_PFX/lib/node_modules/@babel/parser"
  CC_TMP="$(mktemp -d)"; D="$(mk_js api.ts "export const api = 'https://staging.acme.io';")"
  OUT="$(BABEL_PARSER_DIR="" TMPDIR="$CC_TMP" npm_config_prefix="$CC_PFX" bash "$GUARD" "$D" 2>&1)"
  sh_at 'src/api.ts:1' && [ ! -e "$CC_TMP/node-compile-cache" ] && ok "js-107 the global parser lookup leaves no node-compile-cache in TMPDIR" || bad "js-107 the global parser lookup leaves no node-compile-cache in TMPDIR"
  rm -rf "$D" "$CC_PFX" "$CC_TMP"
  # A file over 4 MB is not parsed. It takes the double-quoted grep.
  D="$(mk_js big.js x)"; { printf "export const a = 'http://localhost:3000';\n"; head -c 4300000 /dev/zero | tr '\0' ' '; printf '\n'; } > "$D/src/big.js"
  OUT="$(bash "$GUARD" "$D" 2>&1)"; ! rr_has 'APPLE-2.1-STAGING-BACKEND' && R1=1 || R1=0
  { printf 'export const a = "http://localhost:3000";\n'; head -c 4300000 /dev/zero | tr '\0' ' '; printf '\n'; } > "$D/src/big.js"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  [ "$R1" = 1 ] && sh_at 'src/big.js:1' && ok "js-108 a file over 4 MB skips the parser and takes the double-quoted grep" || bad "js-108 a file over 4 MB skips the parser and takes the double-quoted grep"
  rm -rf "$D"
  # A file the parser returns no row for takes the double-quoted grep, never a hit with no line.
  FN="$(mktemp -d)"; REALNODE="$(command -v node)"
  printf '#!/bin/bash\ncase "$2" in *firstHits*) "%s" "$@" | grep -v /drop.js; exit "${PIPESTATUS[0]}" ;; esac\nexec "%s" "$@"\n' "$REALNODE" "$REALNODE" > "$FN/node"; chmod +x "$FN/node"
  D="$(mk_js drop.js "export const a = 'http://localhost:3000';")"
  OUT="$(PATH="$FN:$PATH" bash "$GUARD" "$D" 2>&1)"; ! rr_has 'APPLE-2.1-STAGING-BACKEND' && R1=1 || R1=0
  printf 'export const a = "http://localhost:3000";\n' > "$D/src/drop.js"
  OUT="$(PATH="$FN:$PATH" bash "$GUARD" "$D" 2>&1)"
  [ "$R1" = 1 ] && sh_at 'src/drop.js:1' && ok "js-109 a file with no parser row takes the double-quoted grep" || bad "js-109 a file with no parser row takes the double-quoted grep"
  rm -rf "$D" "$FN"
  # #2423 review. A parser planted in the scanned app is never loaded unless APP_STORE_GUARD_TRUST_PROJECT_BABEL=1.
  NOGLOBAL="$(mktemp -d)"; printf '#!/bin/sh\necho /nonexistent\n' > "$NOGLOBAL/npm"; chmod +x "$NOGLOBAL/npm"
  D="$(mk_js api.js "const a = 'https://staging.acme.io';
const b = \"http://localhost:3000\";")"; plant_parser "$D"
  OUT="$(BABEL_PARSER_DIR="" PATH="$NOGLOBAL:$PATH" bash "$GUARD" "$D" 2>&1)"
  sh_at 'src/api.js:2' && [ ! -e "$D/node_modules/@babel/parser/MARKER" ] && ok "js-51 a parser planted in the app is not loaded, the double-quoted grep runs" || bad "js-51 a parser planted in the app is not loaded, the double-quoted grep runs"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  sh_at 'src/api.js:1' && [ ! -e "$D/node_modules/@babel/parser/MARKER" ] && ok "js-52 with a trusted parser the planted one is still not loaded" || bad "js-52 with a trusted parser the planted one is still not loaded"
  OUT="$(BABEL_PARSER_DIR="$D/node_modules/@babel/parser" PATH="$NOGLOBAL:$PATH" bash "$GUARD" "$D" 2>&1)"
  sh_at 'src/api.js:2' && [ ! -e "$D/node_modules/@babel/parser/MARKER" ] && ok "js-53 a BABEL_PARSER_DIR inside the scanned app is refused" || bad "js-53 a BABEL_PARSER_DIR inside the scanned app is refused"
  OUT="$(APP_STORE_GUARD_TRUST_PROJECT_BABEL=1 bash "$GUARD" "$D" 2>&1)"
  [ -e "$D/node_modules/@babel/parser/MARKER" ] && ok "js-54 APP_STORE_GUARD_TRUST_PROJECT_BABEL=1 uses the copy in the app" || bad "js-54 APP_STORE_GUARD_TRUST_PROJECT_BABEL=1 uses the copy in the app"
  rm -rf "$D" "$NOGLOBAL"
  D="$(mk_js api.ts "export const api = 'https://staging.acme.io';
export const b = \"http://localhost:3000\";")"
  NONODE="$(mktemp -d)"; for b in bash grep sed awk find xargs tr head mktemp cat rm printf wc sort uniq cut plutil xmllint dirname basename date; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$NONODE/$b"; done
  OUT="$(PATH="$NONODE" bash "$GUARD" "$D" 2>&1)"
  sh_at 'src/api.ts:2' && ok "js-15 without node the double-quoted grep still runs" || bad "js-15 without node the double-quoted grep still runs"
  rm -rf "$D" "$NONODE"
  # #2423 review. The double-quoted fallback says so in one report line, with no change to the exit code.
  JS_NOTE='Note. Single-quoted and template strings in JS and TS files were not checked'
  NOGLOBAL="$(mktemp -d)"; printf '#!/bin/sh\necho /nonexistent\n' > "$NOGLOBAL/npm"; chmod +x "$NOGLOBAL/npm"
  D="$(mk_js api.ts "export const api = 'https://api.acme.io';")"
  OUT="$(bash "$GUARD" "$D" 2>&1)"; RC1=$?
  ! rr_has "$JS_NOTE" && ok "js-126 with a trusted parser the fallback note is absent" || bad "js-126 with a trusted parser the fallback note is absent"
  OUT="$(BABEL_PARSER_DIR="" PATH="$NOGLOBAL:$PATH" bash "$GUARD" "$D" 2>&1)"; RC2=$?
  rr_has "$JS_NOTE" && rr_has 'BABEL_PARSER_DIR or run npm i -g @babel/parser' && [ "$RC1" = "$RC2" ] && ok "js-125 with no parser the report notes the double-quoted fallback, exit code unchanged" || bad "js-125 with no parser the report notes the double-quoted fallback, exit code unchanged"
  rm -rf "$D" "$NOGLOBAL"
else
  echo "SKIP  js-1 to js-129 (no node or no @babel/parser at $BABEL_PARSER_DIR)"
fi
# Issue #2425. React Native strips if (__DEV__) from the release build. The dev region is skipped.
# The else, the prod side of a ternary, and any host outside the guard still fire.
D="$(mk_rn_ship api.ts 'if (__DEV__) { fetch("http://localhost:3000"); }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "dev-1 a localhost inside if (__DEV__) stays silent" || bad "dev-1 a localhost inside if (__DEV__) stays silent"
rm -rf "$D"
D="$(mk_rn_ship api.tsx 'if (__DEV__) {
  const el = <View style={{ flex: 1 }} />;
  fetch("http://localhost:3000");
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "dev-2 a localhost inside a JSX __DEV__ block stays silent" || bad "dev-2 a localhost inside a JSX __DEV__ block stays silent"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'if (__DEV__) {
  fetch("http://localhost:1");
} else {
  fetch("https://staging.acme.io");
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.ts:4' && ok "dev-3 the else of if (__DEV__) still fires" || bad "dev-3 the else of if (__DEV__) still fires"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'const u = __DEV__
  ? "http://localhost:3000"
  : "https://staging.acme.io";')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.ts:3' && ok "dev-4 the prod side of a __DEV__ ternary still fires" || bad "dev-4 the prod side of a __DEV__ ternary still fires"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'const u = __DEV__ ? "http://localhost:3000" : "https://api.acme.io";')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "dev-5 the dev side of a __DEV__ ternary stays silent" || bad "dev-5 the dev side of a __DEV__ ternary stays silent"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'if (!__DEV__) {
  fetch("https://api.acme.io");
} else {
  fetch("http://localhost:3000");
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "dev-6 the else of if (!__DEV__) stays silent" || bad "dev-6 the else of if (!__DEV__) stays silent"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'if (!__DEV__) {
  fetch("https://staging.acme.io");
} else {
  fetch("https://api.acme.io");
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.ts:2' && ok "dev-7 the if branch of if (!__DEV__) still fires" || bad "dev-7 the if branch of if (!__DEV__) still fires"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'if (__DEV__) { fetch("http://localhost:1"); }
const api = "http://localhost:3000";')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.ts:2' && ok "dev-8 a localhost outside __DEV__ still fires" || bad "dev-8 a localhost outside __DEV__ still fires"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'if (__DEV__ || flag) { fetch("http://localhost:3000"); }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.ts:1' && ok "dev-9 a __DEV__ || condition still fires" || bad "dev-9 a __DEV__ || condition still fires"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'if (__DEV__) {
fetch("http://localhost:3000");')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.ts:2' && ok "dev-10 an unclosed __DEV__ block still fires" || bad "dev-10 an unclosed __DEV__ block still fires"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'if (__DEV__) fetch("http://localhost:3000");')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.ts:1' && bad "dev-11 a braceless __DEV__ body read by the parser is skipped" || ok "dev-11 a braceless __DEV__ body read by the parser is skipped"
rm -rf "$D"
body=$(cat <<'EOF'
if (__DEV__) { const s = 'brace { here'; }
const api = "http://localhost:3000";
EOF
)
D="$(mk_rn_ship api.ts "$body")"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.ts:2' && ok "dev-12 a brace inside a string does not hide the next host" || bad "dev-12 a brace inside a string does not hide the next host"
rm -rf "$D"
body=$(cat <<'EOF'
if (__DEV__) { const s = 'brace } here'; fetch("http://localhost:3000"); }
EOF
)
D="$(mk_rn_ship api.ts "$body")"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "dev-13 a closing brace inside a string does not end the __DEV__ block" || bad "dev-13 a closing brace inside a string does not end the __DEV__ block"
rm -rf "$D"
D="$(mk_rn_ship api.js 'const u = __DEV__ ?? "http://localhost:3000";')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.js:1' && ok "dev-14 a host after __DEV__ ?? still fires" || bad "dev-14 a host after __DEV__ ?? still fires"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'if (__DEV__) {
  fetch("http://localhost:1");
} else if (ok) {
  fetch("https://staging.acme.io");
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.ts:4' && ok "dev-15 an else if after if (__DEV__) still fires" || bad "dev-15 an else if after if (__DEV__) still fires"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'const u = !__DEV__ ? "https://api.acme.io" : "http://localhost:3000";
const api = "https://staging.acme.io";')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.ts:2' && ok "dev-16 the dev side of !__DEV__ ? prod : dev is skipped" || bad "dev-16 the dev side of !__DEV__ ? prod : dev is skipped"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'const api = preview || __DEV__ ? "http://localhost:3000" : "https://api.acme.io";')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.ts:1' && ok "dev-17 a ternary whose condition only contains __DEV__ still fires" || bad "dev-17 a ternary whose condition only contains __DEV__ still fires"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'const api = preview ? !__DEV__ ? "https://api.acme.io" : "http://localhost:3000" : "https://staging.acme.io";')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.ts:1' && ok "dev-18 a !__DEV__ ternary nested in another ternary still fires" || bad "dev-18 a !__DEV__ ternary nested in another ternary still fires"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'const api = !!__DEV__ ? "https://api.acme.io" : "http://localhost:3000";')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.ts:1' && ok "dev-19 !!__DEV__ is not read as !__DEV__" || bad "dev-19 !!__DEV__ is not read as !__DEV__"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'const config = { apiUrl: __DEV__ ? "http://localhost:3000" : "https://api.acme.io" };')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "dev-20 a __DEV__ ternary as an object property value stays silent" || bad "dev-20 a __DEV__ ternary as an object property value stays silent"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'const api = prod ? "https://api.acme.io" : __DEV__ ? "http://localhost:3000" : "https://beta.acme.io";')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "dev-21 a __DEV__ ternary on the else side of another ternary stays silent" || bad "dev-21 a __DEV__ ternary on the else side of another ternary stays silent"
rm -rf "$D"
# A file over 512 KB is searched as it is, so the blanking cannot run past the hook timeout.
D="$(mk_rn_ship big.js 'if (__DEV__) { fetch("http://localhost:3000"); }')"
awk 'BEGIN { for (i = 0; i < 16000; i++) print "{ id: 1, label: \"Generated data\" }," }' >> "$D/src/big.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/big.js:1' && ok "dev-22 a file over 512 KB is searched without the __DEV__ blanking" || bad "dev-22 a file over 512 KB is searched without the __DEV__ blanking"
rm -rf "$D"
D="$(mk_rn_ship App.tsx 'function App() {
 if (__DEV__) { return <Text>You'"'"'re in development</Text>; }
 fetch("http://localhost:3000");
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/App.tsx:3' && ok "dev-23 an apostrophe in JSX text does not hide a later URL" || bad "dev-23 an apostrophe in JSX text does not hide a later URL"
rm -rf "$D"
D="$(mk_rn_ship api.js 'function setup(payload) {
 if (__DEV__) {
  if (payload) /^\{/.test(payload) || console.warn("Expected JSON");
 }
 fetch("http://localhost:3000");
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/api.js:5' && ok "dev-24 a brace inside a regex does not hide a later URL" || bad "dev-24 a brace inside a regex does not hide a later URL"
rm -rf "$D"
D="$(mk_rn_ship App.tsx 'function App() {
  const banner = !__DEV__ ? null : <Text>Dev'"'"'s on</Text>;
  fetch("http://localhost:3000");
  return banner;
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/App.tsx:3' && ok "dev-25 an apostrophe in JSX on the dev side of a ternary does not hide the next statement" || bad "dev-25 an apostrophe in JSX on the dev side of a ternary does not hide the next statement"
rm -rf "$D"
D="$(mk_rn_ship api.ts 'const u = __DEV__
  ? "http://localhost:3000"
  : "https://api.acme.io";')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'Coverage. complete ios=1' && ! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "dev-26 a __DEV__ ternary split over three lines stays silent" || bad "dev-26 a __DEV__ ternary split over three lines stays silent"
rm -rf "$D"

D="$(mk_ship 'let api = "https://api.acme.io"')"; mkdir -p "$D/.github/workflows"
printf 'jobs:\n  e2e:\n    steps:\n      - run: curl "http://localhost:8081/status"\n' > "$D/.github/workflows/e2e.yml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "ns-1 a localhost in a GitHub workflow stays silent" || bad "ns-1 a localhost in a GitHub workflow stays silent"
rm -rf "$D"
D="$(mk_ship 'let api = "https://api.acme.io"')"; mkdir -p "$D/e2e" "$D/.maestro" "$D/__e2e__/flows"
printf 'appId: io.acme\n---\n- inputText: "http://localhost:3000"\n' > "$D/e2e/login.yaml"
printf 'appId: io.acme\n---\n- openLink: "http://127.0.0.1:8080"\n' > "$D/.maestro/open.yaml"
printf -- '- inputText: "https://staging.acme.io"\n' > "$D/__e2e__/flows/login.yml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "ns-2 a localhost in e2e, .maestro and __e2e__ flows stays silent" || bad "ns-2 a localhost in e2e, .maestro and __e2e__ flows stays silent"
rm -rf "$D"
D="$(mk_ship 'let api = "https://api.acme.io"')"
printf '{"name":"t","scripts":{"start":"react-native start --host \\"127.0.0.1\\""},"proxy":"http://localhost:3000"}\n' > "$D/package.json"
printf 'workflows:\n  test:\n    scripts:\n      - script: curl "http://localhost:8080"\n' > "$D/bitrise.yml"
printf 'e2e:\n  script: ["curl http://localhost:8080", "echo \\"http://localhost\\""]\n' > "$D/.gitlab-ci.yml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "ns-3 a localhost in package.json, bitrise.yml and .gitlab-ci.yml stays silent" || bad "ns-3 a localhost in package.json, bitrise.yml and .gitlab-ci.yml stays silent"
rm -rf "$D"
D="$(mk_ship 'let api = "https://api.acme.io"')"; mkdir -p "$D/src"
printf '{"name":"t","config":{"apiUrl":"http://localhost:3000"}}\n' > "$D/package.json"
printf "import {config} from '../package.json';\nfetch(config.apiUrl);\n" > "$D/src/App.tsx"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "ns-3b a localhost in a package.json the app imports is still reported" || bad "ns-3b a localhost in a package.json the app imports is still reported"
rm -rf "$D"
D="$(mk_ship 'let api = "https://api.acme.io"')"; mkdir -p "$D/src"
printf '{"name":"t","config":{"apiUrl":"http://localhost:3000"}}\n' > "$D/package.json"
printf "<script>\nconst {config} = require('../package');\n</script>\n" > "$D/src/App.vue"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "ns-3c an extensionless require from a Vue file still keeps package.json" || bad "ns-3c an extensionless require from a Vue file still keeps package.json"
rm -rf "$D"
D="$(mk_ship 'let api = "https://api.acme.io"')"; mkdir -p "$D/src"
printf '{"name":"t","config":{"apiUrl":"http://localhost:3000"}}\n' > "$D/package.json"
printf 'import {config} from "@root/package.json";\nfetch(config.apiUrl);\n' > "$D/src/App.tsx"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "ns-3d a package.json imported through a path alias still ships" || bad "ns-3d a package.json imported through a path alias still ships"
rm -rf "$D"
D="$(mk_ship 'let api = "https://api.acme.io"')"; mkdir -p "$D/src"
printf '{"name":"t","config":{"apiUrl":"http://localhost:3000"}}\n' > "$D/package.json"
printf 'const {config} = require(\n"../package.json"\n);\n' > "$D/src/App.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "ns-3e a require split across lines still keeps package.json" || bad "ns-3e a require split across lines still keeps package.json"
rm -rf "$D"
D="$(mk_ship 'let api = "https://api.acme.io"')"; mkdir -p "$D/src"
printf '{"name":"t","config":{"apiUrl":"http://localhost:3000"}}\n' > "$D/package.json"
printf 'import pkg from "@root/package";\n' > "$D/src/App.tsx"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "ns-3f an extensionless alias still keeps package.json" || bad "ns-3f an extensionless alias still keeps package.json"
rm -rf "$D"
D="$(mk_ship 'let api = "https://api.acme.io"')"; mkdir -p "$D/src"
printf '{"name":"t","config":{"apiUrl":"http://localhost:3000"}}\n' > "$D/package.json"
printf 'import raw from "../package.json?raw";\n' > "$D/src/App.ts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "ns-3g a Vite query import still keeps package.json" || bad "ns-3g a Vite query import still keeps package.json"
rm -rf "$D"
D="$(mk_ship 'let api = "https://api.acme.io"')"; mkdir -p "$D/src"
printf '{"name":"t","config":{"apiUrl":"http://localhost:3000"}}\n' > "$D/package.json"
printf 'const {config} = require(\x60../package.json\x60);\n' > "$D/src/App.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'APPLE-2.1-STAGING-BACKEND' && ok "ns-3h a backtick require still keeps package.json" || bad "ns-3h a backtick require still keeps package.json"
rm -rf "$D"
D="$(mk_ship 'let api = "http://localhost:3000"')"; mkdir -p "$D/.github/workflows"
printf -- '- run: curl "http://localhost:8081"\n' > "$D/.github/workflows/ci.yml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'App/Net.swift:1' && ok "ns-4 a release string beside a CI file still fires, and is the one named" || bad "ns-4 a release string beside a CI file still fires, and is the one named"
rm -rf "$D"
D="$(mk_rn_ship a.ts 'export const x = 1')"
printf '{"expo":{"name":"t","extra":{"apiUrl":"http://localhost:3000"}}}\n' > "$D/app.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'app.json:1' && ok "ns-5 a localhost in app.json still fires" || bad "ns-5 a localhost in app.json still fires"
rm -rf "$D"
D="$(mk_ship 'let x = 1')"
printf 'targets:\n  App:\n    settings:\n      API_URL: "https://staging.acme.io"\n' > "$D/project.yml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'project.yml:4' && ok "ns-6 a staging host in an XcodeGen project.yml still fires" || bad "ns-6 a staging host in an XcodeGen project.yml still fires"
rm -rf "$D"
P="$(mktemp -d)"; mkdir -p "$P/e2e/app/App"; printf '<plist/>' > "$P/e2e/app/App/Info.plist"
printf 'let api = "http://localhost:3000"\n' > "$P/e2e/app/App/Net.swift"
OUT="$(bash "$GUARD" "$P/e2e/app" 2>&1)"
sh_at 'App/Net.swift:1' && ok "ns-7 a project inside a folder named e2e is still read" || bad "ns-7 a project inside a folder named e2e is still read"
rm -rf "$P"
D="$(mk_rn_ship e2eConfig.ts 'export const api = "http://localhost:3000";')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
sh_at 'src/e2eConfig.ts:1' && ok "ns-8 a source file named e2e-something still fires" || bad "ns-8 a source file named e2e-something still fires"
rm -rf "$D"
D="$(mk_ship 'let x = 1')"; mkdir -p "$D/.github"
printf 'body: "lorem ipsum dolor sit"\n' > "$D/.github/ISSUE_TEMPLATE.yml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! rr_has 'BOTH-PLACEHOLDER' && ok "ns-9 placeholder text in a .github template stays silent" || bad "ns-9 placeholder text in a .github template stays silent"
rm -rf "$D"
D="$(mk_ship 'let copy = "lorem ipsum dolor sit"')"; mkdir -p "$D/.github"
printf 'body: "lorem ipsum"\n' > "$D/.github/ISSUE_TEMPLATE.yml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
rr_has 'BOTH-PLACEHOLDER' && ok "ns-10 placeholder text in shipping Swift still fires" || bad "ns-10 placeholder text in shipping Swift still fires"
rm -rf "$D"
# The placeholder finding reads the same list, so it names the shipping file too. Twenty test files, so\n# one is listed before the shipping file whatever order the file system returns.
D="$(mk_rn_ship copy.ts 'export const body = "lorem ipsum dolor sit";')"
for i in 01 02 03 04 05 06 07 08 09 10 11 12 13 14 15 16 17 18 19 20; do
  mkdir -p "$D/src/f$i"; printf "it('renders', () => expect(render('lorem ipsum')).toBeTruthy())\n" > "$D/src/f$i/copy.test.ts"
done
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q '^      file\. src/copy\.ts:1$' <<<"$(grep -A1 'BOTH-PLACEHOLDER' <<<"$OUT")" && ok "ptr-4 the placeholder finding names the shipping file, not a test file" || bad "ptr-4 the placeholder finding names the shipping file, not a test file"
rm -rf "$D"

# ImageCreator is discontinued in the 27 OS family. A call fires. The sheet, a comment, and a string do not.
ic_app() {  # $1 filename under App/, $2 source
  local d; d="$(mktemp -d)"; mkdir -p "$d/App"
  printf '<plist/>' > "$d/App/Info.plist"
  printf '%s\n' "$2" > "$d/App/$1"
  echo "$d"
}
ic_has() { grep -q 'APPLE-IMAGEPLAYGROUND-IMAGECREATOR-DISCONTINUED' <<<"$OUT"; }
ic_at() { grep -q "^      file\\. $1$" <<<"$OUT"; }

D="$(ic_app A.swift 'import ImagePlayground
let creator = try ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "ImageCreator() in Swift fires and names the line" || bad "ImageCreator() in Swift fires and names the line"
rm -rf "$D"
D="$(ic_app A.swift 'let creator = try ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() in a Swift file without an ImagePlayground import stays silent" || bad "ImageCreator() in a Swift file without an ImagePlayground import stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
let styles = ImageCreator.availableStyles')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "ImageCreator. member use fires" || bad "ImageCreator. member use fires"
rm -rf "$D"
D="$(ic_app A.m '@import ImagePlayground;
NSString *note = @"ImageCreator()";
ImageCreator *c = [[ImageCreator alloc] init];')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "Objective-C never fires, ImageCreator is a Swift-only API" || bad "Objective-C never fires, ImageCreator is a Swift-only API"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
let creator = try ImageCreator()
let sheet = ImagePlaygroundViewController()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "ImageCreator() still fires when the sheet is in the same file" || bad "ImageCreator() still fires when the sheet is in the same file"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
let help = """
/* Start a comment using this marker
"""
let creator = ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:5' && ok "a comment marker inside a multiline string does not hide ImageCreator()" || bad "a comment marker inside a multiline string does not hide ImageCreator()"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
let sheet = ImagePlaygroundViewController()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImagePlaygroundViewController alone stays silent" || bad "ImagePlaygroundViewController alone stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
import SwiftUI
struct G: View {
    var body: some View { Text("Draw").imagePlaygroundSheet(isPresented: $open) }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "imagePlaygroundSheet alone stays silent" || bad "imagePlaygroundSheet alone stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
// let creator = try ImageCreator()
let sheet = ImagePlaygroundViewController() // ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() in a line comment stays silent" || bad "ImageCreator() in a line comment stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
/*
let creator = try ImageCreator()
*/
let sheet = ImagePlaygroundViewController()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() in a block comment stays silent" || bad "ImageCreator() in a block comment stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
/* outer
/* inner */
let creator = try ImageCreator()
*/
let sheet = ImagePlaygroundViewController()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() in a nested Swift block comment stays silent" || bad "ImageCreator() in a nested Swift block comment stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
/* outer /* inner */ still a comment */
let creator = try ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "ImageCreator() after a closed nested Swift comment fires" || bad "ImageCreator() after a closed nested Swift comment fires"
rm -rf "$D"
D="$(ic_app A.m '/* a /* b */ ImageCreator *c = [[ImageCreator alloc] init];')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an Objective-C file stays silent even with nested block comments" || bad "an Objective-C file stays silent even with nested block comments"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
struct ImageCreator {}
let renderer = ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an app type named ImageCreator stays silent" || bad "an app type named ImageCreator stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
let renderer = ImageCreator()')"
printf 'final class ImageCreator {\n}\n' > "$D/App/Renderer.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an app type named ImageCreator in another file stays silent" || bad "an app type named ImageCreator in another file stays silent"
rm -rf "$D"
D="$(ic_app A.m '@interface ImageCreator : NSObject
@end
ImageCreator *c = [[ImageCreator alloc] init];')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an Objective-C class named ImageCreator stays silent" || bad "an Objective-C class named ImageCreator stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
// class ImageCreator wraps the system type
let creator = try ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "a declaration in a comment does not hide ImageCreator()" || bad "a declaration in a comment does not hide ImageCreator()"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
final class ImageCreator {
  func make() async throws { let c = try await ImagePlayground.ImageCreator() }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "ImagePlayground.ImageCreator() fires next to an app type of that name" || bad "ImagePlayground.ImageCreator() fires next to an app type of that name"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
/*
class ImageCreator wraps the system type
*/
let creator = try await ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:5' && ok "a declaration in a block comment does not hide ImageCreator()" || bad "a declaration in a block comment does not hide ImageCreator()"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
@available(iOS 15.0, *) final class ImageCreator {}
let renderer = ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an app type behind @available(...) stays silent" || bad "an app type behind @available(...) stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
enum MyImagePlayground {
  struct ImageCreator {}
}
let c = MyImagePlayground.ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a namespace ending in ImagePlayground is not the Image Playground module" || bad "a namespace ending in ImagePlayground is not the Image Playground module"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if DEBUG
func probe() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() under #if DEBUG stays silent, a Release build never compiles it" || bad "ImageCreator() under #if DEBUG stays silent, a Release build never compiles it"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
enum Rendering { struct ImageCreator {} }
func make() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a nested app type named ImageCreator silences unqualified calls, the scan cannot follow Swift lookup" || bad "a nested app type named ImageCreator silences unqualified calls, the scan cannot follow Swift lookup"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
enum Rendering {
  struct ImageCreator {}
  static func make() -> ImageCreator { ImageCreator() }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a call inside the type that nests ImageCreator stays silent" || bad "a call inside the type that nests ImageCreator stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
let c = Rendering.ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator under another namespace stays silent" || bad "ImageCreator under another namespace stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
enum Rendering { struct ImageCreator {} }
extension Rendering { static func make() -> ImageCreator { ImageCreator() } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a nested app type used from an extension stays silent" || bad "a nested app type used from an extension stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
protocol ImageCreating { static func make() }
protocol Renderer { associatedtype ImageCreator: ImageCreating }
extension Renderer { func render() { ImageCreator.make() } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an associatedtype named ImageCreator stays silent" || bad "an associatedtype named ImageCreator stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
protocol ImageCreating { init() }
func create<ImageCreator: ImageCreating>(_: ImageCreator.Type) -> ImageCreator { ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a generic parameter named ImageCreator stays silent" || bad "a generic parameter named ImageCreator stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
protocol ImageCreating { init() }
func create<ImageCreator>() -> ImageCreator where ImageCreator: ImageCreating { ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a generic parameter constrained in a where clause stays silent" || bad "a generic parameter constrained in a where clause stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
protocol P { init() }
func create<
  ImageCreator: P
>(_: ImageCreator.Type) -> ImageCreator { ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a generic parameter list split across lines stays silent" || bad "a generic parameter list split across lines stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if DEBUG
let mode = 1
#else
func make() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:5' && ok "ImageCreator() in the #else of #if DEBUG fires, Release compiles it" || bad "ImageCreator() in the #else of #if DEBUG fires, Release compiles it"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if !DEBUG
func make() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "ImageCreator() under #if !DEBUG fires, Release compiles it" || bad "ImageCreator() under #if !DEBUG fires, Release compiles it"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws {
#if DEBUG
    _ = try await ImageCreator()
#endif
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() under #if DEBUG alone stays silent, Release drops it" || bad "ImageCreator() under #if DEBUG alone stays silent, Release drops it"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if compiler(>=6.1)
func make() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "ImageCreator() under #if compiler(>=6.1) fires, every SDK that has it passes" || bad "ImageCreator() under #if compiler(>=6.1) fires, every SDK that has it passes"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if compiler(<6.0)
func make() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() under #if compiler(<6.0) stays silent" || bad "ImageCreator() under #if compiler(<6.0) stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if os(macOS)
let probe = true
#else
func probe() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:5' && ok "ImageCreator() in the #else of #if os(macOS) fires" || bad "ImageCreator() in the #else of #if os(macOS) fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
typealias ImageCreator = ImagePlayground.ImageCreator
func make() async throws {
    let creator = try await ImageCreator()
    _ = creator
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:4' && ok "a typealias back to ImagePlayground.ImageCreator does not silence calls" || bad "a typealias back to ImagePlayground.ImageCreator does not silence calls"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws { _ = try await ImageCreator() }')"
python3 -c 'import sys; t = open(sys.argv[1], encoding="utf-8").read(); open(sys.argv[1], "w", encoding="utf-8").write(chr(0xFEFF) + t)' "$D/App/A.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "a UTF-8 BOM before import ImagePlayground still fires" || bad "a UTF-8 BOM before import ImagePlayground still fires"
rm -rf "$D"
D="$(ic_app A.swift '#if DEBUG
import ImagePlayground
let c = try ImageCreator()
#endif')"
python3 -c 'import sys; t = open(sys.argv[1], encoding="utf-8").read(); open(sys.argv[1], "w", encoding="utf-8").write(chr(0xFEFF) + t)' "$D/App/A.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a UTF-8 BOM before #if DEBUG still keeps the body out of Release" || bad "a UTF-8 BOM before #if DEBUG still keeps the body out of Release"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
typealias ImageCreator = MyRenderer
let c = ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a typealias to an app type named ImageCreator still silences calls" || bad "a typealias to an app type named ImageCreator still silences calls"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
protocol P { init() }
func make<T: Collection<String>, ImageCreator: P>(_: T) -> ImageCreator { ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a generic parameter after a nested generic constraint stays silent" || bad "a generic parameter after a nested generic constraint stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if os(iOS)
let probe = true
#elseif DEBUG
func probe() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() under #elseif DEBUG stays silent" || bad "ImageCreator() under #elseif DEBUG stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
protocol P { init() }
func make<T: Collection<(String, Int)>, ImageCreator: P>(_: T, creator: ImageCreator.Type) -> ImageCreator { ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a generic parameter after a tuple constraint stays silent" || bad "a generic parameter after a tuple constraint stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if canImport(ImagePlayground)
func make() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "ImageCreator() under #if canImport fires, Release keeps it" || bad "ImageCreator() under #if canImport fires, Release keeps it"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if os(iOS) && !targetEnvironment(macCatalyst)
func make() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "ImageCreator() under a platform-only #if fires" || bad "ImageCreator() under a platform-only #if fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if INTERNAL_BUILD
let creatorType = ImageCreator.self
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "ImageCreator under a custom build flag fires, a Release build may set it" || bad "ImageCreator under a custom build flag fires, a Release build may set it"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if !(DEBUG)
func release() {}
#else
let creator = ImageCreator()
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() under #if !(DEBUG) stays silent" || bad "ImageCreator() under #if !(DEBUG) stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if !DEBUG
func release() {}
#elseif os(macOS)
let creator = ImageCreator()
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() in an #elseif after #if !DEBUG stays silent" || bad "ImageCreator() in an #elseif after #if !DEBUG stays silent"
rm -rf "$D"
D="$(ic_app Renderer.h 'struct Renderer {};
using ImageCreator = Renderer;
inline auto makeRenderer() { return ImageCreator(); }')"
printf 'import ImagePlayground\nlet r = ImageCreator()\n' > "$D/App/Use.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a C++ using alias named ImageCreator silences a Swift call" || bad "a C++ using alias named ImageCreator silences a Swift call"
rm -rf "$D"
D="$(ic_app Renderer.h 'struct Renderer {};
typedef Renderer ImageCreator;
inline auto makeRenderer() { return ImageCreator(); }')"
printf 'import ImagePlayground\nlet r = ImageCreator()\n' > "$D/App/Use.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a C typedef named ImageCreator silences a Swift call" || bad "a C typedef named ImageCreator silences a Swift call"
rm -rf "$D"
D="$(ic_app Renderer.h 'typedef struct { int width; } ImageCreator;')"
printf 'import ImagePlayground\nlet c = ImageCreator(width: 1)\n' > "$D/App/Editor.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an anonymous C typedef named ImageCreator silences a Swift call" || bad "an anonymous C typedef named ImageCreator silences a Swift call"
rm -rf "$D"
D="$(ic_app Renderer.h 'struct { int width; } ImageCreator;')"
printf 'import ImagePlayground\nlet c = ImageCreator(width: 1)\n' > "$D/App/Editor.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ok "a C variable named ImageCreator is not a type and still fires" || bad "a C variable named ImageCreator is not a type and still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
protocol P { init() }
func make<T, /* renderer */ ImageCreator: P>(_: T) -> ImageCreator { ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a generic parameter after a block comment stays silent" || bad "a generic parameter after a block comment stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
protocol P { init() }
func make<T, // renderer
ImageCreator: P>(_: T, creator: ImageCreator.Type) -> ImageCreator { ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a generic parameter after a line comment stays silent" || bad "a generic parameter after a line comment stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
protocol P { init() }
func make<T: Collection<() -> Void>, ImageCreator: P>(_: T, creator: ImageCreator.Type) -> ImageCreator { ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a generic parameter after a function-type constraint stays silent" || bad "a generic parameter after a function-type constraint stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func creatorType<ImageCreator>(_: ImageCreator.Type) -> Any.Type { ImageCreator.self }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an unconstrained generic parameter named ImageCreator stays silent" || bad "an unconstrained generic parameter named ImageCreator stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
protocol P { init() }
func make<ImageCreator /* implementation */: P>() -> ImageCreator { ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a generic parameter with a comment before its constraint stays silent" || bad "a generic parameter with a comment before its constraint stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
import RenderingKit
let renderer = RenderingKit::ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "another module selector, RenderingKit::ImageCreator, stays silent" || bad "another module selector, RenderingKit::ImageCreator, stays silent"
rm -rf "$D"
D="$(ic_app Model.swift 'struct ImageCreator {}')"
printf 'import ImagePlayground\nlet renderer = ImageCreator()\n' > "$D/App/Editor.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an app type in a file without the import still silences an importing file" || bad "an app type in a file without the import still silences an importing file"
rm -rf "$D"
D="$(ic_app A.swift '@preconcurrency import ImagePlayground
func make() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "an attributed import counts as an ImagePlayground import" || bad "an attributed import counts as an ImagePlayground import"
rm -rf "$D"
D="$(ic_app A.swift '// import ImagePlayground
func make() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a commented-out import does not count" || bad "a commented-out import does not count"
rm -rf "$D"
D="$(ic_app A.swift 'import RenderingKit
/*
import ImagePlayground
*/
let c = ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an import inside a block comment does not count" || bad "an import inside a block comment does not count"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
@available(iOS 18.4, *) func make() async throws { if #unavailable(iOS 27.0) { _ = try await ImageCreator() } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() kept for systems before 27 stays silent" || bad "ImageCreator() kept for systems before 27 stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws {
    if #available(iOS 27, *) {
        print(27)
    } else {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() in the else of #available(iOS 27) stays silent" || bad "ImageCreator() in the else of #available(iOS 27) stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws { _ = try await ImageCreator() }
func refresh() { if #available(iOS 27, *) { print(27) } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "a version 27 check elsewhere in the file does not hide a call" || bad "a version 27 check elsewhere in the file does not hide a call"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws {
    if #available(iOS 27, *) {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:4' && ok "ImageCreator() inside #available(iOS 27) fires, it runs where the API is gone" || bad "ImageCreator() inside #available(iOS 27) fires, it runs where the API is gone"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws {
    guard #unavailable(iOS 27) else { return }
    _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "code after guard #unavailable(iOS 27) stays silent" || bad "code after guard #unavailable(iOS 27) stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func a() {
    guard #unavailable(iOS 27) else { return }
}
func make() async throws {
    _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:6' && ok "a guard #unavailable in another function does not hide a call" || bad "a guard #unavailable in another function does not hide a call"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws {
    guard #available(iOS 27, *) else {
        _ = try await ImageCreator()
        return
    }
    print(27)
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "the else of guard #available(iOS 27) stays silent" || bad "the else of guard #available(iOS 27) stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws {
    guard #available(iOS 27, *) else { return }
    _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:4' && ok "code after guard #available(iOS 27) fires" || bad "code after guard #available(iOS 27) fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make(f: Bool) async throws {
    if #available(iOS 27, *) {
        print(27)
    } else if f {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an else if after #available(iOS 27) stays silent" || bad "an else if after #available(iOS 27) stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws {
    if #available(iOS 18, *) {
        print(18)
    } else {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an else after #available(iOS 18) stays silent, it only runs below 18" || bad "an else after #available(iOS 18) stays silent, it only runs below 18"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make(enabled: Bool) async throws {
    if #unavailable(iOS 27),
       enabled {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a multi-line #unavailable(iOS 27) condition stays silent" || bad "a multi-line #unavailable(iOS 27) condition stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make(enabled: Bool) async throws {
    guard #available(iOS 27, *), enabled else {
        _ = try await ImageCreator()
        return
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:4' && ok "the else of a compound guard #available(iOS 27) fires" || bad "the else of a compound guard #available(iOS 27) fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make(enabled: Bool) async throws {
    if #available(iOS 27, *), enabled {
        print(27)
    } else {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:6' && ok "the else of a compound if #available(iOS 27) fires" || bad "the else of a compound if #available(iOS 27) fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make(enabled: Bool, fallback: Bool) async throws {
    if #unavailable(iOS 27), enabled || fallback {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "#unavailable(iOS 27) with a comma clause holding || stays silent" || bad "#unavailable(iOS 27) with a comma clause holding || stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws {
    if #unavailable(iOS 30) {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:4' && ok "#unavailable(iOS 30) fires, it runs on 27 to 29" || bad "#unavailable(iOS 30) fires, it runs on 27 to 29"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws {
    if #available(iOS 30, *) {
        print(30)
    } else {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:6' && ok "the else of #available(iOS 30) fires, it runs on 27 to 29" || bad "the else of #available(iOS 30) fires, it runs on 27 to 29"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws {
    if #available(iOS 26, *) {
        print(26)
    } else {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "the else of #available(iOS 26) stays silent" || bad "the else of #available(iOS 26) stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws {
    if #unavailable(iOS 27)
    {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "#unavailable(iOS 27) with the brace on its own line stays silent" || bad "#unavailable(iOS 27) with the brace on its own line stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func m() async throws { if #available(iOS 18.4, *) { _ = try await ImageCreator() } else { print(1) } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "the first branch of a one-line #available(iOS 18.4) with an else fires" || bad "the first branch of a one-line #available(iOS 18.4) with an else fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func m() async throws { if #available(iOS 27, *) { print(1) } else { _ = try await ImageCreator() } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "the else of a one-line #available(iOS 27) stays silent" || bad "the else of a one-line #available(iOS 27) stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func m() async throws {
    if #available(iOS 27, *) { print("https://api.myapp.dev") }
    else {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a URL string before the else does not break block reading" || bad "a URL string before the else does not break block reading"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func m() async throws {
    if #unavailable(iOS 27) {
        print("{")
    }
    _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:6' && ok "a brace inside a string does not open a block" || bad "a brace inside a string does not open a block"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws { if #unavailable(iOS 27), [1].contains(where: { $0 > 0 }) { _ = try await ImageCreator() } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a closure inside a #unavailable(iOS 27) condition keeps the check" || bad "a closure inside a #unavailable(iOS 27) condition keeps the check"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws {
    if #unavailable(iOS 27),
       [1].contains(where: {
           $0 > 0
       }) {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a multi-line closure inside a #unavailable(iOS 27) condition keeps the check" || bad "a multi-line closure inside a #unavailable(iOS 27) condition keeps the check"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws {
    if #available(iOS 27, *) {
        let payload = #"{"message": "}"}"#
        print(payload)
    } else {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "braces in a raw string do not break block reading" || bad "braces in a raw string do not break block reading"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws {
    if [1].contains(where: { n in if #unavailable(iOS 27) { return n > 0 }; return n > 0 }) {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:4' && ok "an availability check inside a closure is not an outer gate" || bad "an availability check inside a closure is not an outer gate"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(enabled: Bool) async throws {
    if #unavailable(iOS 27),
       // Legacy fallback
       enabled { _ = try await ImageCreator() }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a comment between condition clauses keeps the #unavailable(iOS 27) check" || bad "a comment between condition clauses keeps the #unavailable(iOS 27) check"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws { if #unavailable (iOS 27) { _ = try await ImageCreator() } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a space before the parenthesis of #unavailable still counts" || bad "a space before the parenthesis of #unavailable still counts"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(enabled: Bool) async throws {
    if #unavailable(iOS 27) { print(1) }
    // next block
    if enabled {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:6' && ok "a comment line before a new if does not join it to the earlier condition" || bad "a comment line before a new if does not join it to the earlier condition"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(enabled: Bool) async throws { if enabled { return } else if #available(iOS 27, *) { return } else { _ = try await ImageCreator() } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an else if after an #available(iOS 27) branch stays silent" || bad "an else if after an #available(iOS 27) branch stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws {
    guard #unavailable(iOS 27)
    else { return }
    _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a guard #unavailable(iOS 27) with else on the next line stays silent" || bad "a guard #unavailable(iOS 27) with else on the next line stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws { if #available(iOS 27, *) { return }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an early return under #available(iOS 27) stays silent" || bad "an early return under #available(iOS 27) stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws {
    if #available(iOS 27, *) {
        print(1)
        return
    }
    _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "other statements before the early return still gate the code after it" || bad "other statements before the early return still gate the code after it"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make(e: Bool) async throws {
    if #available(iOS 27, *) {
        if e { return }
        print(1)
    }
    _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:7' && ok "a return that only sometimes runs does not gate the code after it" || bad "a return that only sometimes runs does not gate the code after it"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make(enabled: Bool) async throws { if !enabled { return } else if #available(iOS 27, *) { return }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an else if early return gates the code after it when every branch exits" || bad "an else if early return gates the code after it when every branch exits"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make(a: Bool) async throws { if a { print(1) } else if #available(iOS 27, *) { return }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "an else if early return does not gate when an earlier branch falls through" || bad "an else if early return does not gate when an earlier branch falls through"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws {
 guard
 #unavailable(iOS 27)
 else { return }
 _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a guard with #unavailable(iOS 27) on the next line stays silent" || bad "a guard with #unavailable(iOS 27) on the next line stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(enabled: Bool, notice: Bool) async throws { if !enabled { return } else if #available(iOS 27, *) { if notice { print(1) }; return }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a block nested in an else if branch keeps the chain exit" || bad "a block nested in an else if branch keeps the chain exit"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ legacy: Bool) async throws { switch legacy { case true: if #available(iOS 27, *) { return }; _ = try await ImageCreator(); case false: return } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an if after a case label still gates" || bad "an if after a case label still gates"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ x: Bool) async throws { switch x { case false: if #available(iOS 27, *) { return }; print(1); case true: _ = try await ImageCreator() } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "an early exit in one case does not gate the next case" || bad "an early exit in one case does not gate the next case"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws { for _ in [1] { if #available(iOS 27, *) { continue }; _ = try await ImageCreator() } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "continue under #available(iOS 27) gates the rest of the loop body" || bad "continue under #available(iOS 27) gates the rest of the loop body"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws { if #unavailable(iOS 27) { let r = #/[^}]+/#; _ = try await ImageCreator() } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a brace in a Swift regex literal does not close the block" || bad "a brace in a Swift regex literal does not close the block"
rm -rf "$D"
D="$(ic_app A.swift 'import Foundation
import ImagePlayground
func make() async throws { guard #unavailable(iOS 27) else { return }; _ = NotificationCenter.default; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok ".default is not a case label" || bad ".default is not a case label"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
enum E { case a, b }
func make(_ e: E) async throws { guard #unavailable(iOS 27) else { return }; if case .a = e { print(1) }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "if case is not a case label" || bad "if case is not a case label"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func fallback(default n: Int)->Int { n }; func f() async throws { guard #unavailable(iOS 27) else { return }; _ = fallback(default: 0); _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a default: argument label is not a case label" || bad "a default: argument label is not a case label"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws { if #unavailable(iOS 27) { let r = /[^}]+/; _ = try await ImageCreator() } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a brace in a bare regex literal does not close the block" || bad "a brace in a bare regex literal does not close the block"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws { do { if #available(iOS 27, *) { return } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a do block that returns on 27 gates the code after it" || bad "a do block that returns on 27 gates the code after it"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws { do { try g(); if #available(iOS 27, *) { return } } catch { }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "a do block with a catch still fires" || bad "a do block with a catch still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ x: ProcessInfo.ThermalState) async throws { switch x { case .nominal: if #available(iOS 27, *) { return }
@unknown default: _ = try await ImageCreator() } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "@unknown default: starts a new case" || bad "@unknown default: starts a new case"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws { if #available(iOS 27, *) { return try await presenter
.present() }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a return split across lines still exits" || bad "a return split across lines still exits"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func fallback(default n: Int)->Int { n }
func f() async throws {
    guard #unavailable(iOS 27) else { return }
    _ = fallback(
        default: 0
    )
    _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a default: argument on its own line is not a case label" || bad "a default: argument on its own line is not a case label"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ x: Int) async throws { switch x { case 0, 1: if #available(iOS 27, *) { return }; _ = try await ImageCreator()
default: break } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "the commas of a grouped case label do not break the gate after it" || bad "the commas of a grouped case label do not break the gate after it"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws { if #available(iOS 27, *) { return try await
 modern() }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a return whose expression wraps after await still exits" || bad "a return whose expression wraps after await still exits"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(items: [Int]) async throws { if #unavailable(iOS 27), items.contains { $0 > 0 } { _ = try await ImageCreator() } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a trailing closure in the condition keeps the #unavailable gate" || bad "a trailing closure in the condition keeps the #unavailable gate"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(useCache: Bool) async throws { if #available(iOS 27, *) { if useCache { return } else { return } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an if and else that both return gate the code after them" || bad "an if and else that both return gate the code after them"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(useCache: Bool) async throws { if #available(iOS 27, *) { if useCache { return } else { print(1) } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "an if and else where only one returns still fires" || bad "an if and else where only one returns still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
@available(iOS, introduced: 18.4, obsoleted: 27.0)
func legacy() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "@available obsoleted at iOS 27 keeps the body off iOS 27" || bad "@available obsoleted at iOS 27 keeps the body off iOS 27"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
@available(iOS, introduced: 18.4, obsoleted: 28.0)
func legacy() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "@available obsoleted at iOS 28 still fires" || bad "@available obsoleted at iOS 28 still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
enum Mode { case a, b }; func f(_ mode: Mode) async throws { if #available(iOS 27, *) { switch mode { case .a: return; case .b: return } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a switch where every case returns gates the code after it" || bad "a switch where every case returns gates the code after it"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
enum Mode { case a, b }; func f(_ mode: Mode) async throws { if #available(iOS 27, *) { switch mode { case .a: return; case .b: break } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "a switch with a case that breaks still fires" || bad "a switch with a case that breaks still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
@available(macOS, introduced: 15.4, obsoleted: 27.0)
func legacy() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "@available(macOS, obsoleted: 27.0) still compiles the body for iOS" || bad "@available(macOS, obsoleted: 27.0) still compiles the body for iOS"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
struct Renderer {}
@available(*, unavailable, renamed: "Renderer")
typealias LegacyRenderer = Renderer
func make() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:5' && ok "an @available on an earlier declaration does not cover the next one" || bad "an @available on an earlier declaration does not cover the next one"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
@available(iOS, introduced: 18.4, obsoleted: 27)
func make(
 prompt: String
) async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "@available above a signature that wraps still counts" || bad "@available above a signature that wraps still counts"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
enum Mode { case a(code: Int), b }; func f(_ mode: Mode) async throws { if #available(iOS 27, *) { switch mode { case .a(code: _): return; case .b: return } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an associated value label is not the end of a case label" || bad "an associated value label is not the end of a case label"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
@available(
 iOS, introduced: 18.4, obsoleted: 27.0
)
func legacy() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an @available attribute that wraps across lines still counts" || bad "an @available attribute that wraps across lines still counts"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws {
 if #available(iOS 27, *) {
  do { return try await modern() }
  catch { throw error }
 }
 _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a do and catch that both exit gate the code after them" || bad "a do and catch that both exit gate the code after them"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws {
 if #available(iOS 27, *) {
  do { return try await modern() }
  catch { print(error) }
 }
 _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:7' && ok "a catch that falls through still fires" || bad "a catch that falls through still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import SwiftUI
import ImagePlayground
@available(iOS, introduced: 18.4, obsoleted: 27)
@SwiftUI.ViewBuilder
func legacyView() -> some View { Text("Generate").task { _ = try? await ImageCreator() } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a qualified attribute such as @SwiftUI.ViewBuilder keeps the @available above it" || bad "a qualified attribute such as @SwiftUI.ViewBuilder keeps the @available above it"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
@available(iOS, introduced: 18.4, obsoleted: 27)
func legacy(
 mode: Int = .init()
) async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok ".init() in a default argument is not a declaration" || bad ".init() in a default argument is not a declaration"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ mode: Int, _ cached: Bool) async throws { if #available(iOS 27, *) { switch mode { case 1: if cached { return } else { return }; default: return } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a case that ends with an if and else that both return exits" || bad "a case that ends with an if and else that both return exits"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ mode: Int, _ cached: Bool) async throws { if #available(iOS 27, *) { switch mode { case 1: if cached { return }; default: return } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "a case that ends with an if and no else still fires" || bad "a case that ends with an if and no else still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
@available(iOS, introduced: 18.4, obsoleted: 27)
func legacy(onProgress: (Double) -> Void = { _ in }) async throws {
 _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a default closure in the parameters keeps the @available above it" || bad "a default closure in the parameters keeps the @available above it"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func generate(_ remote: Bool) async throws {
 if #available(iOS 27, *) {
 switch remote {
 case true: do { return } catch { return }
 case false: return
 }
 }
 _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a case that ends with a do and catch that both exit" || bad "a case that ends with a do and catch that both exit"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
@available(iOS, introduced: 18.4, obsoleted: 27)
func legacy(onProgress: (Double) -> Void = { value in
 let percentage = Int(value * 100)
 print(percentage)
}) async throws {
 _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a let inside a default closure is not the declaration" || bad "a let inside a default closure is not the declaration"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
@available(iOS, obsoleted: 27)
typealias LegacyCreatorError = ImageCreator.Error')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a typealias marked obsoleted at 27 is not reported" || bad "a typealias marked obsoleted at 27 is not reported"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
typealias CreatorError = ImageCreator.Error')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "a typealias with no availability is still reported" || bad "a typealias with no availability is still reported"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ n: Int, _ b: Bool) async throws { if #available(iOS 27, macOS 27, *) { switch n { case 0: switch b { case true: return; case false: return }; default: return } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a nested switch whose every case returns exits" || bad "a nested switch whose every case returns exits"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ n: Int, _ b: Bool) async throws { if #available(iOS 27, macOS 27, *) { switch n { case 0: switch b { case true: return; case false: break }; default: return } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "a nested switch with a case that breaks still fires" || bad "a nested switch with a case that breaks still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ n: Int, _ b: Bool) async throws { if #available(iOS 27, macOS 27, *) { switch n { case 0: switch b { case true: return
case false: break }; default: return } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "a nested switch whose cases sit on separate lines and one breaks still fires" || bad "a nested switch whose cases sit on separate lines and one breaks still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ n: Int, _ b: Bool) async throws {
 if #available(iOS 27, *) {
  switch n {
  case 0:
   switch b {
   case true: return
   case false: return
   }
  default: return
  }
 }
 _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a nested switch on separate lines whose every case returns exits" || bad "a nested switch on separate lines whose every case returns exits"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ n: Int) async throws { if #available(iOS 27, *) { switch n { case 0: print(n); fallthrough; default: return } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "fallthrough into a returning case exits" || bad "fallthrough into a returning case exits"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ n: Int) async throws { if #available(iOS 27, *) { switch n { case 0: print(n); fallthrough; default: break } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "fallthrough into a case that breaks still fires" || bad "fallthrough into a case that breaks still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ n: Int, _ xs: [Int]) async throws { if #available(iOS 27, *) { switch n { case 0: if xs.contains(where: { $0 > 0 }) { return } else { return }; default: return } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a closure in an if condition is not a branch" || bad "a closure in an if condition is not a branch"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws {
 if #available(iOS 27, macOS 27, *) {
#if os(iOS)
 return try await mobile()
#else
 return try await desktop()
#endif
 }
 _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "#if and #else that both return exit" || bad "#if and #else that both return exit"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws {
 if #available(iOS 27, macOS 27, *) {
#if os(iOS)
 return try await mobile()
#endif
 }
 _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:8' && ok "#if with no #else still fires" || bad "#if with no #else still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ n: Int, _ b: Bool) async throws { if #available(iOS 27, *) { switch n { case 0: if b { return }
else { return }; default: return } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an else on its own line continues the if" || bad "an else on its own line continues the if"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ n: Int, _ b: Bool) async throws { if #available(iOS 27, *) { switch n { case 0: if b { return }
else { print(1) }; default: return } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "an else on its own line that falls through still fires" || bad "an else on its own line that falls through still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ n: Int) async throws {
 if #available(iOS 27, *) {
  switch n {
  case 0:
   do { return }
   catch { return }
  default: return
  }
 }
 _ = try await ImageCreator()
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a catch on its own line continues the do" || bad "a catch on its own line continues the do"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ n: Int, _ xs: [Int]) async throws { if #available(iOS 27, *) { switch n { case 0: if xs.contains { $0 > 0 } { return } else { return }; default: return } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a trailing closure in the condition is not a branch" || bad "a trailing closure in the condition is not a branch"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async { if #unavailable(iOS 27), let c = try? await ImageCreator() { print(c) } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a call after #unavailable in the same condition is gated" || bad "a call after #unavailable in the same condition is gated"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async { if #available(iOS 27, *), let c = try? await ImageCreator() { print(c) } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "a call after #available in the same condition still fires" || bad "a call after #available in the same condition still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async { if let c = try? await ImageCreator(), #unavailable(iOS 27) { print(c) } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "a call before #unavailable in the condition still fires" || bad "a call before #unavailable in the condition still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws -> String {
if #available(iOS 27, *) {
return """
Use the sheet.
"""
}
let c = try await ImageCreator()
return String(describing: c)
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "returning a multiline string is an early return" || bad "returning a multiline string is an early return"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async { if #available(iOS 27, *) { print(27) } else if let c = try? await ImageCreator() { print(c) } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an else if condition after if #available(iOS 27) is gated" || bad "an else if condition after if #available(iOS 27) is gated"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ x: Bool) async { if #available(iOS 27, *), x { print(27) } else if let c = try? await ImageCreator() { print(c) } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "an else if after #available with another clause still fires" || bad "an else if after #available with another clause still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async { if #unavailable(iOS 27), let c =
 try? await ImageCreator() { print(c) } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a condition that wraps after = keeps its #unavailable gate" || bad "a condition that wraps after = keeps its #unavailable gate"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ disabled: Bool, _ flags: [Flag]) async { if disabled {} else if flags.contains(where: { flag in
if #available(iOS 27, *) { return flag.enabled } else { return flag.legacyEnabled } }), let creator = try? await ImageCreator() { print(creator) } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "an else inside a closure in an else if condition does not gate it" || bad "an else inside a closure in an else if condition does not gate it"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ n: Int, _ b: Bool) async throws { if #available(iOS 27, *) { switch n { case 0: if b
{ return } else { return }; default: return } }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a brace on the line after if b still forms the if" || bad "a brace on the line after if b still forms the if"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws -> ImageCreator? { if #available(iOS 27, *) { return(nil) }; return try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "return(nil) with no space is an early return" || bad "return(nil) with no space is an early return"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws { if #available(iOS 27, *) { returnValue(nil) }; _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "a call named returnValue is not a return and still fires" || bad "a call named returnValue is not a return and still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
let diagnosticPattern = /ImageCreator(.+)/')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator inside a regex literal is not a call" || bad "ImageCreator inside a regex literal is not a call"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
let p = #/
  ImageCreator(.+)
/#')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator inside an extended regex literal is not a call" || bad "ImageCreator inside an extended regex literal is not a call"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
let p = #/
  x
/#
func f() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:5' && ok "a call after a multiline regex is still reported on its own line" || bad "a call after a multiline regex is still reported on its own line"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ b: Bool) async throws -> String { if #available(iOS 27, *) { return b
 ? "sheet"
 : "service" }; _ = try await ImageCreator(); return "legacy" }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a ternary wrapped over lines after return is still a return" || bad "a ternary wrapped over lines after return is still a return"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ b: Bool) async throws -> String { if #available(iOS 27, *) { let s = b
 ? "sheet"
 : "service"; print(s) }; _ = try await ImageCreator(); return "legacy" }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:4' && ok "a wrapped ternary that is not returned still fires" || bad "a wrapped ternary that is not returned still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f(_ x: Bool) async {
 if #available(iOS 27, *) {
  print(27)
 } else if x {
  print(1)
 } else if let c = try? await ImageCreator() {
  print(c)
 }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an else if chain on separate lines after if #available(iOS 27) is gated" || bad "an else if chain on separate lines after if #available(iOS 27) is gated"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func a() { if #available(iOS 27, *) { print(1) } }
func b() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "an availability check in another function does not silence the call" || bad "an availability check in another function does not silence the call"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func f() async throws {
    if #unavailable(iOS 27.1) {
        _ = try await ImageCreator()
    }
}')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:4' && ok "#unavailable(iOS 27.1) still lets iOS 27.0 through" || bad "#unavailable(iOS 27.1) still lets iOS 27.0 through"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
import struct Graphics.ImageCreator
func make() async throws { _ = try await ImagePlayground.ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "a qualified call fires next to a selective import of another module" || bad "a qualified call fires next to a selective import of another module"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws { if #available(iOS 26, *) { _ = try await ImageCreator() } }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "an #available check below 27 still fires" || bad "an #available check below 27 still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func make() async throws { _ = try await ImageCreator() }')"
printf 'import struct Graphics.ImageCreator\n' > "$D/App/Render.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "a selective import in another file does not silence this file" || bad "a selective import in another file does not silence this file"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
import struct Graphics.ImageCreator
let c = ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a selective import of another module ImageCreator stays silent" || bad "a selective import of another module ImageCreator stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import class ImagePlayground.ImageCreator
let c = try ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "a selective import of the ImagePlayground ImageCreator fires" || bad "a selective import of the ImagePlayground ImageCreator fires"
rm -rf "$D"
D="$(ic_app Exports.swift '@_exported import ImagePlayground')"
printf 'func make() async throws { _ = try await ImageCreator() }\n' > "$D/App/Use.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/Use.swift:1' && ok "an @_exported import in another file counts for every Swift file" || bad "an @_exported import in another file counts for every Swift file"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground;
func make() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "an import with a trailing semicolon counts" || bad "an import with a trailing semicolon counts"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
let pool: Array<ImageCreator> = []
let c = try ImageCreator()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "Array<ImageCreator> is a use, so the call still fires" || bad "Array<ImageCreator> is a use, so the call still fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if compiler(>=6.3)
let usesSheet = true
#else
func legacy() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:5' && ok "the #else of #if compiler(>=6.3) fires, the toolchain may be older" || bad "the #else of #if compiler(>=6.3) fires, the toolchain may be older"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if compiler(>=6.3)
func make() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "ImageCreator() under #if compiler(>=6.3) fires" || bad "ImageCreator() under #if compiler(>=6.3) fires"
rm -rf "$D"
for v in 6.1 6.2 9.0; do
D="$(ic_app A.swift "import ImagePlayground
#if compiler(>=$v)
func make() async throws { _ = try await ImageCreator() }
#endif")"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "ImageCreator() under #if compiler(>=$v) fires" || bad "ImageCreator() under #if compiler(>=$v) fires"
rm -rf "$D"
done
D="$(ic_app A.swift 'import ImagePlayground
#if compiler(<6.0)
func make() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() under #if compiler(<6.0) stays silent, a 6.1 toolchain drops it" || bad "ImageCreator() under #if compiler(<6.0) stays silent, a 6.1 toolchain drops it"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if PRO
func make() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "ImageCreator() under #if PRO fires" || bad "ImageCreator() under #if PRO fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if APPSTORE
let usesSheet = true
#else
func make() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:5' && ok "ImageCreator() in the #else of a custom flag fires" || bad "ImageCreator() in the #else of a custom flag fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if DEBUG
let usesSheet = true
#elseif ENABLE_IMAGE_GEN
func make() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:5' && ok "ImageCreator() under #elseif of a custom flag fires" || bad "ImageCreator() under #elseif of a custom flag fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if !DEBUG
let usesSheet = true
#elseif PRO
func make() async throws { _ = try await ImageCreator() }
#endif')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() in an #elseif PRO after a true branch stays silent" || bad "ImageCreator() in an #elseif PRO after a true branch stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
@available(macOS, unavailable)
func make() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "@available(macOS, unavailable) still compiles for iOS, so the call fires" || bad "@available(macOS, unavailable) still compiles for iOS, so the call fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
@available(macCatalyst, unavailable)
func make() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "@available(macCatalyst, unavailable) fires" || bad "@available(macCatalyst, unavailable) fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
@available(visionOS, unavailable, message: "not on visionOS")
func make() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "@available(visionOS, unavailable, message:) fires" || bad "@available(visionOS, unavailable, message:) fires"
rm -rf "$D"
for plat in iOS iOSApplicationExtension '*'; do
D="$(ic_app A.swift "import ImagePlayground
@available($plat, unavailable)
func make() async throws { _ = try await ImageCreator() }")"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "@available($plat, unavailable) keeps the body off iOS and stays silent" || bad "@available($plat, unavailable) keeps the body off iOS and stays silent"
rm -rf "$D"
done
D="$(ic_app A.swift 'import ImagePlayground
typealias Gen = ImageCreator
func make() async throws { _ = try await Gen() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:3' && ok "a call through typealias Gen = ImageCreator fires" || bad "a call through typealias Gen = ImageCreator fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
typealias Gen = ImagePlayground.ImageCreator')"
printf 'func make() async throws { _ = try await Gen.init() }\n' > "$D/App/Use.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/Use.swift:1' && ok "a call through a qualified typealias declared in another file fires" || bad "a call through a qualified typealias declared in another file fires"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
typealias Gen = ImageCreator
// let c = Gen()
let note = "Gen()"
let gen = MyGen()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "a typealias with no call, a comment or a longer name stays silent" || bad "a typealias with no call, a comment or a longer name stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import SwiftUI; import ImagePlayground
func make() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:2' && ok "import ImagePlayground after another import on the same line counts" || bad "import ImagePlayground after another import on the same line counts"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
#if compiler(>=6.3)
let usesSheet = true
#endif
func make() async throws { _ = try await ImageCreator() }')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
ic_has && ic_at 'App/A.swift:5' && ok "ImageCreator() after a closed #if compiler block still fires" || bad "ImageCreator() after a closed #if compiler block still fires"
rm -rf "$D"
D="$(ic_app A.swift 'struct ImageCreator {}')"
i=0; while [ "$i" -lt 5100 ]; do printf 'let v%s = 1\n' "$i" > "$D/App/F$i.swift"; i=$((i + 1)); done
printf 'import ImagePlayground\nlet renderer = ImageCreator()\n' > "$D/App/Z.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "an app type still counts when the project has more than 5000 source files" || bad "an app type still counts when the project has more than 5000 source files"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
let note = "say \"ImageCreator()\""
let raw = #"ImageCreator()"#
let sheet = ImagePlaygroundViewController()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() in a string or a raw string stays silent" || bad "ImageCreator() in a string or a raw string stays silent"
rm -rf "$D"
D="$(ic_app A.swift 'import ImagePlayground
func MyImageCreator() {}
let view = ImageCreatorView()')"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator inside a longer name stays silent" || bad "ImageCreator inside a longer name stays silent"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/app/src/main/java/t"
printf '<plist/>' > "$D/App/Info.plist"
printf 'let x = 1\n' > "$D/App/A.swift"
printf 'import ImagePlayground\nval c = ImageCreator()\n' > "$D/app/src/main/java/t/Src.kt"
printf 'const c = ImageCreator()\n' > "$D/App/web.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() in Kotlin or JavaScript stays silent" || bad "ImageCreator() in Kotlin or JavaScript stays silent"
rm -rf "$D"
D="$(mktemp -d)"; mkdir -p "$D/App" "$D/AppTests" "$D/Pods/ImagePlayground"
printf '<plist/>' > "$D/App/Info.plist"
printf 'let x = 1\n' > "$D/App/A.swift"
printf 'import ImagePlayground\nlet creator = try ImageCreator()\n' > "$D/AppTests/T.swift"
printf 'let creator = ImageCreator()\n' > "$D/Pods/ImagePlayground/Gen.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
! ic_has && ok "ImageCreator() in a test directory or Pods stays silent" || bad "ImageCreator() in a test directory or Pods stays silent"
rm -rf "$D"

# macOS ships bash 3.2 as /bin/bash. CI runs a newer bash, so only a Mac run catches a 3.2 parse error.
if [ -x /bin/bash ] && /bin/bash -c '[ "${BASH_VERSINFO[0]}" -lt 4 ]'; then
  /bin/bash -n "$GUARD" 2>/dev/null && ok "bash32 the guard parses under macOS /bin/bash 3.2" || bad "bash32 the guard parses under macOS /bin/bash 3.2"
fi

# Xcode writes SDK-conditional build setting keys in quotes.
D="$(gs_ios ok.swift 'let a = 1')"
mkdir_proj "$D" 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;
        "IPHONEOS_DEPLOYMENT_TARGET[sdk=iphoneos*]" = 12.0;'
gs_check "ios13-quoted-1 a quoted device override below the floor is flagged" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 1
D="$(gs_ios ok.swift 'let a = 1')"
mkdir_proj "$D" 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;
        "IPHONEOS_DEPLOYMENT_TARGET[sdk=iphoneos*]" = 15.0;'
gs_check "ios13-quoted-2 a quoted device override above the floor stays silent" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 0
D="$(gs_ios ok.swift 'let a = 1')"
mkdir_proj "$D" 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;
        "IPHONEOS_DEPLOYMENT_TARGET[sdk=iphonesimulator*]" = 12.0;'
gs_check "ios13-quoted-3 a simulator-only 12.0 does not count" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 0
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/App.xcodeproj"
printf "{\n P1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n IPHONEOS_DEPLOYMENT_TARGET = 12.0;\n };\n name = Release;\n };\n A1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.x.app;\n \"IPHONEOS_DEPLOYMENT_TARGET[sdk=iphonesimulator*]\" = 15.0;\n };\n name = Release;\n };\n}\n" > "$D/App.xcodeproj/project.pbxproj"
gs_check "ios13-quoted-4 a simulator-only 15.0 does not hide an inherited 12.0" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 1
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/App.xcodeproj"
printf "{\n P1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n IPHONEOS_DEPLOYMENT_TARGET = 12.0;\n };\n name = Release;\n };\n A1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.p;\n \"IPHONEOS_DEPLOYMENT_TARGET[sdk=iphoneos*]\" = 15.0;\n };\n name = Release;\n };\n A2 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.l;\n };\n name = Release;\n };\n}\n" > "$D/App.xcodeproj/project.pbxproj"
gs_check "ios13-quoted-5 a quoted 15.0 on one app does not hide another app inheriting 12.0" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 1
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/App.xcodeproj"
printf "{\n A1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.a;\n \"IPHONEOS_DEPLOYMENT_TARGET[sdk=iphoneos*]\" = 12.0;\n };\n name = Debug;\n };\n A2 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.a;\n IPHONEOS_DEPLOYMENT_TARGET = 15.0;\n };\n name = Release;\n };\n}\n" > "$D/App.xcodeproj/project.pbxproj"
gs_check "ios13-quoted-6 a quoted 12.0 in Debug only stays silent" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 0
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/App.xcodeproj"
printf "{\n A1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.a;\n \"IPHONEOS_DEPLOYMENT_TARGET[sdk=iphoneos*]\" = 12.0;\n };\n name = Profile;\n };\n A2 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.a;\n IPHONEOS_DEPLOYMENT_TARGET = 15.0;\n };\n name = Release;\n };\n}\n" > "$D/App.xcodeproj/project.pbxproj"
gs_check "ios13-quoted-10 a quoted 12.0 in Profile only stays silent" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 0
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/App.xcodeproj"
printf "{\n P1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_NAME = \"$(TARGET_NAME)\";\n \"IPHONEOS_DEPLOYMENT_TARGET[sdk=iphoneos*]\" = 12.0;\n };\n name = Release;\n };\n A1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.a;\n IPHONEOS_DEPLOYMENT_TARGET = 15.0;\n };\n name = Release;\n };\n}\n" > "$D/App.xcodeproj/project.pbxproj"
gs_check "ios13-quoted-11 a quoted project-level 12.0 the app overrides stays silent" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 0
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/App.xcodeproj"
printf "{\n A1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.a;\n ARCHS = arm64;\n IPHONEOS_DEPLOYMENT_TARGET = 15.0;\n \"IPHONEOS_DEPLOYMENT_TARGET[sdk=iphoneos*]\" = 12.0;\n \"IPHONEOS_DEPLOYMENT_TARGET[sdk=iphoneos*][arch=arm64]\" = 15.0;\n };\n name = Release;\n };\n}\n" > "$D/App.xcodeproj/project.pbxproj"
gs_check "ios13-quoted-12 a more specific arch key may override, so it stays silent" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 0
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/App.xcodeproj"
printf "{\n objects = {\n PR1 = {\n isa = PBXProject;\n buildConfigurationList = CL1;\n };\n CL1 = {\n isa = XCConfigurationList;\n buildConfigurations = (\n P1,\n );\n };\n P1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.acme.App;\n \"IPHONEOS_DEPLOYMENT_TARGET[sdk=iphoneos*]\" = 12.0;\n };\n name = Release;\n };\n A1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.acme.App;\n IPHONEOS_DEPLOYMENT_TARGET = 15.0;\n };\n name = Release;\n };\n };\n}\n" > "$D/App.xcodeproj/project.pbxproj"
gs_check "ios13-quoted-13 a quoted 12.0 in the PBXProject configuration stays silent" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 0
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/App.xcodeproj"
printf "{\n objects = {\n T1 = {\n isa = PBXNativeTarget;\n buildConfigurationList = CL1;\n productType = \"com.apple.product-type.application\";\n };\n T2 = {\n isa = PBXNativeTarget;\n buildConfigurationList = CL2;\n productType = \"com.apple.product-type.bundle.unit-test\";\n };\n CL1 = {\n isa = XCConfigurationList;\n buildConfigurations = (\n A1,\n );\n };\n CL2 = {\n isa = XCConfigurationList;\n buildConfigurations = (\n B1,\n );\n };\n A1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.acme.App;\n IPHONEOS_DEPLOYMENT_TARGET = 15.0;\n };\n name = Release;\n };\n B1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.acme.AppTests;\n IPHONEOS_DEPLOYMENT_TARGET = 15.0;\n \"IPHONEOS_DEPLOYMENT_TARGET[sdk=iphoneos*]\" = 12.0;\n };\n name = Release;\n };\n };\n}\n" > "$D/App.xcodeproj/project.pbxproj"
gs_check "ios13-quoted-14 a quoted 12.0 on a unit-test bundle stays silent" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 0
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/App.xcodeproj"
printf "{\n P1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n \"IPHONEOS_DEPLOYMENT_TARGET[sdk=iphoneos*]\" = 12.0;\n };\n name = Release;\n };\n A1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.a;\n \"IPHONEOS_DEPLOYMENT_TARGET[sdk=iphoneos*]\" = 15.0;\n };\n name = Release;\n };\n}\n" > "$D/App.xcodeproj/project.pbxproj"
gs_check "ios13-quoted-7 a quoted project 12.0 that the app overrides stays silent" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 0
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/App.xcodeproj"
printf "{\n A1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.a;\n IPHONEOS_DEPLOYMENT_TARGET = 15.0;\n \"IPHONEOS_DEPLOYMENT_TARGET[sdk=iphoneos12.*]\" = 12.0;\n };\n name = Release;\n };\n}\n" > "$D/App.xcodeproj/project.pbxproj"
gs_check "ios13-quoted-8 a key tied to an old SDK version stays silent" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 0
D="$(gs_ios ok.swift 'let a = 1')"; mkdir -p "$D/App.xcodeproj"
printf "{\n A1 = {\n isa = XCBuildConfiguration;\n buildSettings = {\n PRODUCT_BUNDLE_IDENTIFIER = com.a;\n IPHONEOS_DEPLOYMENT_TARGET = 15.0;\n // \"IPHONEOS_DEPLOYMENT_TARGET[sdk=iphoneos*]\" = 12.0;\n };\n name = Release;\n };\n}\n" > "$D/App.xcodeproj/project.pbxproj"
gs_check "ios13-quoted-9 a commented-out quoted key stays silent" "$D" 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' 0
# iOS 13 floor resolution (#2401). The iOS 15 check of #2374 never merged, so its false-positive shapes are applied here.
i13_pbx() {  # $1 .xcodeproj dir, $2 project Debug, $3 project Release, $4 app Debug, $5 app Release
  # $6 app Debug xcconfig, $7 app Release xcconfig, $8 project xcconfig (under Config), $9 set to add a second app
  local fr='' bd='' br='' bp='' c
  if [ -n "${9:-}" ]; then
    fr="T2 = {isa = PBXNativeTarget; buildConfigurationList = L2; name = Two; productType = \"com.apple.product-type.application\"; };
		L2 = {isa = XCConfigurationList; buildConfigurations = (UDebug, URelease, ); };"
    for c in Debug Release; do
      fr="$fr
		U$c = {
			isa = XCBuildConfiguration;
			buildSettings = {
				PRODUCT_BUNDLE_IDENTIFIER = com.x.two;
			};
			name = $c;
		};"
    done
  fi
  [ -n "${6:-}" ] && { fr="$fr F1 = {isa = PBXFileReference; path = Config/$6; sourceTree = \"<group>\"; };"; bd='baseConfigurationReference = F1;'; }
  [ -n "${7:-}" ] && { fr="$fr F2 = {isa = PBXFileReference; path = Config/$7; sourceTree = \"<group>\"; };"; br='baseConfigurationReference = F2;'; }
  [ -n "${8:-}" ] && { fr="$fr F3 = {isa = PBXFileReference; path = Config/$8; sourceTree = \"<group>\"; };"; bp='baseConfigurationReference = F3;'; }
  mkdir -p "$1"
  printf '{\n\tobjects = {\n\t\t%s\n\t\tT1 = {\n\t\t\tisa = PBXNativeTarget;\n\t\t\tbuildConfigurationList = L1;\n\t\t\tname = App;\n\t\t\tproductType = "com.apple.product-type.application";\n\t\t};\n\t\tP0 = {\n\t\t\tisa = PBXProject;\n\t\t\tbuildConfigurationList = L0;\n\t\t\ttargets = (\n\t\t\t\tT1,\n\t\t\t);\n\t\t};\n\t\tL0 = {\n\t\t\tisa = XCConfigurationList;\n\t\t\tbuildConfigurations = (\n\t\t\t\tPD,\n\t\t\t\tPR,\n\t\t\t);\n\t\t};\n\t\tL1 = {\n\t\t\tisa = XCConfigurationList;\n\t\t\tbuildConfigurations = (\n\t\t\t\tTD,\n\t\t\t\tTR,\n\t\t\t);\n\t\t};\n\t\tPD = {\n\t\t\tisa = XCBuildConfiguration;\n\t\t\t%s\n\t\t\tbuildSettings = {\n\t\t\t\t%s\n\t\t\t};\n\t\t\tname = Debug;\n\t\t};\n\t\tPR = {\n\t\t\tisa = XCBuildConfiguration;\n\t\t\t%s\n\t\t\tbuildSettings = {\n\t\t\t\t%s\n\t\t\t};\n\t\t\tname = Release;\n\t\t};\n\t\tTD = {\n\t\t\tisa = XCBuildConfiguration;\n\t\t\t%s\n\t\t\tbuildSettings = {\n\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = com.x.app;\n\t\t\t\t%s\n\t\t\t};\n\t\t\tname = Debug;\n\t\t};\n\t\tTR = {\n\t\t\tisa = XCBuildConfiguration;\n\t\t\t%s\n\t\t\tbuildSettings = {\n\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = com.x.app;\n\t\t\t\t%s\n\t\t\t};\n\t\t\tname = Release;\n\t\t};\n\t};\n}\n' \
    "$fr" "$bp" "$2" "$bp" "$3" "$bd" "$4" "$br" "$5" > "$1/project.pbxproj"
}
i13_dir() { local d; d="$(mk_rr_ios '' 'let ready = true')"; mkdir -p "$d/Config"; echo "$d"; }
i13_scheme() {  # $1 scheme folder, $2 configuration the archive action builds, $3 project bundle name
  mkdir -p "$1"; printf '<?xml version="1.0"?>\n<Scheme>\n   <BuildableReference\n      ReferencedContainer = "container:%s">\n   </BuildableReference>\n   <ArchiveAction\n      buildConfiguration = "%s"\n      revealArchiveInOrganizer = "YES">\n   </ArchiveAction>\n</Scheme>\n' "${3:-App.xcodeproj}" "$2" > "$1/App.xcscheme"
}
I13='APPLE-MIN-DEPLOYMENT-TARGET-IOS13'
I13S='App.xcodeproj/xcshareddata/xcschemes'
# Shape 1. xcconfig inheritance.
D="$(i13_dir)"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 12.0\n' > "$D/Config/Base.xcconfig"
i13_pbx "$D/App.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' '' '' Base.xcconfig
gs_check "i13-xc-1 an app target of 15.0 overrides a project xcconfig of 12.0" "$D" "$I13" 0
D="$(i13_dir)"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 15.0\n' > "$D/Config/App.xcconfig"
i13_pbx "$D/App.xcodeproj" 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' '' '' App.xcconfig App.xcconfig ''
gs_check "i13-xc-2 an app xcconfig of 15.0 overrides a project value of 12.0" "$D" "$I13" 0
D="$(i13_dir)"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 12.0\n' > "$D/Config/Base.xcconfig"
i13_pbx "$D/App.xcodeproj" '' '' '' '' '' '' Base.xcconfig
gs_check "i13-xc-3 control, an app inheriting a project xcconfig of 12.0 is flagged" "$D" "$I13" 1
D="$(i13_dir)"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 12.0\n' > "$D/Config/App.xcconfig"
i13_pbx "$D/App.xcodeproj" 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' '' '' App.xcconfig App.xcconfig ''
gs_check "i13-xc-4 control, an app xcconfig of 12.0 over a project 15.0 is flagged" "$D" "$I13" 1
D="$(i13_dir)"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 12.0\n' > "$D/Config/Other.xcconfig"
i13_pbx "$D/App.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' '' '' ''
gs_check "i13-xc-5 control, an xcconfig of 12.0 no project references is still flagged" "$D" "$I13" 1
D="$(i13_dir)"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 12.0\n' > "$D/Config/Base.xcconfig"
i13_pbx "$D/App.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' '' '' Base.xcconfig two
gs_check "i13-xc-6 control, a second app inheriting a project xcconfig of 12.0 is flagged" "$D" "$I13" 1
# A configuration is read as a whole object, whatever the key order and comments.
for t in 'name = Release;\n\t\t\tbuildSettings = {\n\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = com.x.app;\n\t\t\t\tIPHONEOS_DEPLOYMENT_TARGET = 12.0;\n\t\t\t};' \
  'buildSettings = {\n\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = com.x.app;\n\t\t\t\tIPHONEOS_DEPLOYMENT_TARGET = 12.0;\n\t\t\t};\n\t\t\t/* shipping */\n\t\t\tname = Release;'; do
  D="$(i13_dir)"; mkdir -p "$D/App.xcodeproj"
  printf "{\n\tobjects = {\n\t\tT1 = {isa = PBXNativeTarget; buildConfigurationList = L1; name = App; productType = \"com.apple.product-type.application\"; };\n\t\tP0 = {isa = PBXProject; buildConfigurationList = L0; targets = (T1, ); };\n\t\tL0 = {isa = XCConfigurationList; buildConfigurations = (PR, ); };\n\t\tL1 = {isa = XCConfigurationList; buildConfigurations = (TD, TR, ); };\n\t\tPR = {\n\t\t\tisa = XCBuildConfiguration;\n\t\t\tbuildSettings = {\n\t\t\t};\n\t\t\tname = Release;\n\t\t};\n\t\tTD = {\n\t\t\tisa = XCBuildConfiguration;\n\t\t\tbuildSettings = {\n\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = com.x.app;\n\t\t\t\tIPHONEOS_DEPLOYMENT_TARGET = 15.0;\n\t\t\t};\n\t\t\tname = Debug;\n\t\t};\n\t\tTR = {\n\t\t\tisa = XCBuildConfiguration;\n\t\t\t$t\n\t\t};\n\t};\n}\n" > "$D/App.xcodeproj/project.pbxproj"
  gs_check "i13-obj-1 a Release 12.0 is read whatever the key order or comments" "$D" "$I13" 1
done
# Shape 2. Per-configuration values. Only a scheme that archives another configuration makes Debug non-shipping.
D="$(i13_dir)"; i13_scheme "$D/$I13S" Release
i13_pbx "$D/App.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' '' '' ''
gs_check "i13-cfg-1 a Debug 12.0 that no scheme archives stays silent" "$D" "$I13" 0
D="$(i13_dir)"; i13_scheme "$D/$I13S" Release
printf 'IPHONEOS_DEPLOYMENT_TARGET = 12.0\n' > "$D/Config/Debug.xcconfig"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 15.0\n' > "$D/Config/Release.xcconfig"
i13_pbx "$D/App.xcodeproj" '' '' '' '' Debug.xcconfig Release.xcconfig ''
gs_check "i13-cfg-2 a Debug xcconfig of 12.0 that no scheme archives stays silent" "$D" "$I13" 0
D="$(i13_dir)"; i13_scheme "$D/$I13S" Release
i13_pbx "$D/App.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' '' '' ''
gs_check "i13-cfg-3 control, a Release 12.0 beside a Debug 15.0 is flagged" "$D" "$I13" 1
D="$(i13_dir)"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 15.0\n' > "$D/Config/Debug.xcconfig"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 12.0\n' > "$D/Config/Release.xcconfig"
i13_pbx "$D/App.xcodeproj" '' '' '' '' Debug.xcconfig Release.xcconfig ''
gs_check "i13-cfg-4 control, a Release xcconfig of 12.0 is flagged" "$D" "$I13" 1
D="$(i13_dir)"
i13_pbx "$D/App.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' 'OTHER_SETTING = 1; IPHONEOS_DEPLOYMENT_TARGET = 12.0;' '' '' ''
gs_check "i13-cfg-5 control, a Release 12.0 sharing a line with another setting is flagged" "$D" "$I13" 1
D="$(i13_dir)"
i13_pbx "$D/App.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' '' '' ''
gs_check "i13-cfg-6 control, a Debug 12.0 with no scheme found is flagged" "$D" "$I13" 1
D="$(i13_dir)"; i13_scheme "$D/$I13S" Debug
i13_pbx "$D/App.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' '' '' ''
gs_check "i13-cfg-7 control, a Debug 12.0 that a scheme archives is flagged" "$D" "$I13" 1
D="$(i13_dir)"; i13_scheme "$D/$I13S" Release; i13_scheme "$D/App.xcodeproj/xcuserdata/me.xcuserdatad/xcschemes" Debug
i13_pbx "$D/App.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' '' '' ''
gs_check "i13-cfg-8 control, a user scheme that archives Debug keeps a Debug 12.0 flagged" "$D" "$I13" 1
# Shape 3. Conditional keys.
for c in 'sdk=iphonesimulator*' 'arch=x86_64' 'config=Debug'; do
  D="$(i13_dir)"; i13_scheme "$D/$I13S" Release; printf 'IPHONEOS_DEPLOYMENT_TARGET = 15.0\nIPHONEOS_DEPLOYMENT_TARGET[%s] = 12.0\n' "$c" > "$D/Config/App.xcconfig"
  i13_pbx "$D/App.xcodeproj" '' '' '' '' App.xcconfig App.xcconfig ''
  gs_check "i13-cond-1 an xcconfig 12.0 under [$c] stays silent" "$D" "$I13" 0
done
D="$(i13_dir)"
i13_pbx "$D/App.xcodeproj" '' '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;
				IPHONEOS_DEPLOYMENT_TARGET[sdk=iphonesimulator*] = 12.0;' '' '' ''
gs_check "i13-cond-2 an unquoted simulator-only 12.0 in the project stays silent" "$D" "$I13" 0
for c in 'sdk=iphoneos*' 'arch=arm64'; do
  D="$(i13_dir)"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 15.0\nIPHONEOS_DEPLOYMENT_TARGET[%s] = 12.0\n' "$c" > "$D/Config/App.xcconfig"
  i13_pbx "$D/App.xcodeproj" '' '' '' '' App.xcconfig App.xcconfig ''
  gs_check "i13-cond-3 control, an xcconfig 12.0 under [$c] is flagged" "$D" "$I13" 1
done
D="$(i13_dir)"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 15.0\nIPHONEOS_DEPLOYMENT_TARGET[config=Debug] = 12.0\n' > "$D/Config/App.xcconfig"
i13_pbx "$D/App.xcodeproj" '' '' '' '' App.xcconfig App.xcconfig ''
gs_check "i13-cond-4 control, a [config=Debug] 12.0 with no scheme found is flagged" "$D" "$I13" 1
# Shape 4. Mixed-platform projects.
D="$(i13_dir)"
i13_pbx "$D/App.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' '' '' ''
i13_pbx "$D/Mac.xcodeproj" 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'SDKROOT = macosx;' 'SDKROOT = macosx;' '' '' ''
gs_check "i13-plat-1 a macOS app inheriting a project 12.0 stays silent" "$D" "$I13" 0
D="$(i13_dir)"
i13_pbx "$D/App.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' '' '' ''
i13_pbx "$D/Mac.xcodeproj" 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'SDKROOT = iphoneos;' 'SDKROOT = iphoneos;' '' '' ''
gs_check "i13-plat-2 control, a second iOS app inheriting 12.0 is flagged" "$D" "$I13" 1
D="$(i13_dir)"
i13_pbx "$D/Mac.xcodeproj" 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'SDKROOT = macosx;
				SUPPORTED_PLATFORMS = "macosx iphoneos iphonesimulator";' 'SDKROOT = macosx;
				SUPPORTED_PLATFORMS = "macosx iphoneos iphonesimulator";' '' '' ''
gs_check "i13-plat-3 control, a multiplatform app that supports iphoneos is flagged" "$D" "$I13" 1
# Shape 5. Includes and variables.
D="$(i13_dir)"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 12.0\n' > "$D/Config/Base.xcconfig"; printf '#include "Base.xcconfig"\nIPHONEOS_DEPLOYMENT_TARGET = 15.0\n' > "$D/Config/App.xcconfig"
i13_pbx "$D/App.xcodeproj" '' '' '' '' App.xcconfig App.xcconfig ''
gs_check "i13-inc-1 an app xcconfig of 15.0 over an included 12.0 stays silent" "$D" "$I13" 0
D="$(i13_dir)"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 12.0\n' > "$D/Config/Base.xcconfig"; printf '#include "Base.xcconfig"\nOTHER = 1\n' > "$D/Config/App.xcconfig"
i13_pbx "$D/App.xcodeproj" '' '' '' '' App.xcconfig App.xcconfig ''
gs_check "i13-inc-2 control, an included 12.0 left in place is flagged" "$D" "$I13" 1
D="$(i13_dir)"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 12.0\n' > "$D/Config/Deep.xcconfig"; printf '#include "Deep.xcconfig"\n' > "$D/Config/Base.xcconfig"; printf '#include "Base.xcconfig"\nOTHER = 1\n' > "$D/Config/App.xcconfig"
i13_pbx "$D/App.xcodeproj" '' '' '' '' App.xcconfig App.xcconfig ''
gs_check "i13-inc-3 control, a 12.0 two includes deep is still flagged" "$D" "$I13" 1
D="$(i13_dir)"; mkdir -p "$D/Other"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 15.0\n' > "$D/Other/Base.xcconfig"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 12.0\n#include? "Base.xcconfig"\n' > "$D/Config/App.xcconfig"
i13_pbx "$D/App.xcodeproj" '' '' '' '' App.xcconfig App.xcconfig ''
gs_check "i13-inc-4 control, a missing optional include never borrows a same-named file" "$D" "$I13" 1
D="$(i13_dir)"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 12.0\n/*\nIPHONEOS_DEPLOYMENT_TARGET = 15.0\n*/\n' > "$D/Config/App.xcconfig"
i13_pbx "$D/App.xcodeproj" '' '' '' '' App.xcconfig App.xcconfig ''
gs_check "i13-cmt-1 control, a block-commented 15.0 in an xcconfig never overrides a live 12.0" "$D" "$I13" 1
D="$(i13_dir)"
i13_pbx "$D/App.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0; /* was; IPHONEOS_DEPLOYMENT_TARGET = 15.0; */' '' '' ''
gs_check "i13-cmt-2 control, a 15.0 inside a block comment holding a semicolon never overrides a live 12.0" "$D" "$I13" 1
D="$(i13_dir)"
i13_pbx "$D/App.xcodeproj" 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = "$(MIN_IOS)"; MIN_IOS = 15.0;' 'IPHONEOS_DEPLOYMENT_TARGET = "$(MIN_IOS)"; MIN_IOS = 15.0;' '' '' ''
gs_check "i13-var-1 an app 15.0 set through a variable overrides a project 12.0" "$D" "$I13" 0
D="$(i13_dir)"
i13_pbx "$D/App.xcodeproj" 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = "$(MIN_IOS)"; MIN_IOS = 15.0; "MIN_IOS[arch=arm64]" = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = "$(MIN_IOS)"; MIN_IOS = 15.0; "MIN_IOS[arch=arm64]" = 12.0;' '' '' ''
gs_check "i13-var-2 control, a device variant of 12.0 behind the variable is flagged" "$D" "$I13" 1
# Second review. Each case warns on main and stays flagged here.
D="$(i13_dir)"; i13_scheme "$D/A.xcodeproj/xcshareddata/xcschemes" Store A.xcodeproj
i13_pbx "$D/A.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' '' '' ''
i13_pbx "$D/B.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' '' '' ''
gs_check "i13-sch-1 control, another project's scheme never decides what this project ships" "$D" "$I13" 1
D="$(i13_dir)"; i13_scheme "$D/$I13S" release
i13_pbx "$D/App.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' '' '' ''
gs_check "i13-sch-2 control, a scheme name differing only in case still ships Release" "$D" "$I13" 1
D="$(i13_dir)"; mkdir -p "$D/$I13S"
printf '<?xml version="1.0"?>\n<Scheme>\n   <BuildableReference ReferencedContainer = "container:App.xcodeproj"></BuildableReference>\n   <ArchiveAction buildConfiguration = "Release &amp; Store"></ArchiveAction>\n</Scheme>\n' > "$D/$I13S/App.xcscheme"
i13_pbx "$D/App.xcodeproj" 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' '' '' '' '' ''
sed 's/name = Release;/name = "Release \& Store";/' "$D/App.xcodeproj/project.pbxproj" > "$D/p.tmp" && mv "$D/p.tmp" "$D/App.xcodeproj/project.pbxproj"
gs_check "i13-sch-3 control, an XML-escaped archive name matches its configuration" "$D" "$I13" 1
D="$(i13_dir)"
i13_pbx "$D/App.xcodeproj" 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = "\061\062.0";' 'IPHONEOS_DEPLOYMENT_TARGET = "\061\062.0";' '' '' ''
gs_check "i13-esc-1 control, an escaped 12.0 never reads as an override" "$D" "$I13" 1
for c in 'config=Rel*' 'config=*'; do
  D="$(i13_dir)"; i13_scheme "$D/$I13S" Release; printf 'IPHONEOS_DEPLOYMENT_TARGET = 15.0\nIPHONEOS_DEPLOYMENT_TARGET[%s] = 12.0\n' "$c" > "$D/Config/App.xcconfig"
  i13_pbx "$D/App.xcodeproj" '' '' '' '' App.xcconfig App.xcconfig ''
  gs_check "i13-cond-5 control, a Release 12.0 under the pattern [$c] is flagged" "$D" "$I13" 1
done
D="$(i13_dir)"; printf 'IPHONEOS_DEPLOYMENT_TARGET = 15.0\nIPHONEOS_DEPLOYMENT_TARGET[config=*] = 12.0\n' > "$D/Config/App.xcconfig"
i13_pbx "$D/App.xcodeproj" '' '' '' '' App.xcconfig App.xcconfig ''
gs_check "i13-cond-6 control, a [config=*] 12.0 with no scheme found is flagged" "$D" "$I13" 1
for p in 'SUPPORTED_PLATFORMS = "$(PLATS)"; PLATS = "macosx iphoneos iphonesimulator";' 'SUPPORTED_PLATFORMS = (macosx, iphoneos, iphonesimulator, );'; do
  D="$(i13_dir)"; printf 'SDKROOT = macosx\n' > "$D/Config/Mac.xcconfig"
  i13_pbx "$D/Mac.xcodeproj" 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' "$p" "$p" Mac.xcconfig Mac.xcconfig ''
  gs_check "i13-plat-4 control, a platform list that is not a literal string never proves a target is not iOS" "$D" "$I13" 1
done
# Final review. Each case warns on main and stays flagged here.
for ref in "ReferencedContainer='container:App.xcodeproj'" 'ReferencedContainer="container:App&#46;xcodeproj"'; do
  D="$(i13_dir)"; i13_scheme "$D/$I13S" Release; mkdir -p "$D/App.xcworkspace/xcshareddata/xcschemes"
  printf '<?xml version="1.0"?>\n<Scheme>\n   <BuildableReference %s></BuildableReference>\n   <ArchiveAction buildConfiguration = "Debug"></ArchiveAction>\n</Scheme>\n' "$ref" > "$D/App.xcworkspace/xcshareddata/xcschemes/Debug.xcscheme"
  i13_pbx "$D/App.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' '' '' ''
  gs_check "i13-sch-4 control, a workspace scheme that archives Debug is read however it quotes the project" "$D" "$I13" 1
done
D="$(i13_dir)"; i13_scheme "$D/$I13S" Release; mkdir -p "$D/Other.xcodeproj/xcshareddata/xcschemes"; printf '<Scheme\n' > "$D/Other.xcodeproj/xcshareddata/xcschemes/Broken.xcscheme"
i13_pbx "$D/App.xcodeproj" '' '' 'IPHONEOS_DEPLOYMENT_TARGET = 12.0;' 'IPHONEOS_DEPLOYMENT_TARGET = 15.0;' '' '' ''
gs_check "i13-sch-5 control, a scheme that cannot be parsed keeps every warning" "$D" "$I13" 1
D="$(i13_dir)"; printf 'SDKROOT = iphoneos\nIPHONEOS_DEPLOYMENT_TARGET = $(MIN_IOS)\nMIN_IOS = 12.0\nIPHONEOS_DEPLOYMENT_TARGET[sdk=iphonesimulator*] = 12.0\n' > "$D/Config/App.xcconfig"
i13_pbx "$D/App.xcodeproj" '' '' '' '' App.xcconfig App.xcconfig ''
gs_check "i13-var-3 control, a 12.0 through a variable beside a simulator-only 12.0 is flagged" "$D" "$I13" 1
D="$(i13_dir)"; printf 'IPHONEOS_DEPLOYMENT_TARGET[sdk=iphonesimulator*] = 12.0\n#include "Missing.xcconfig"\n' > "$D/Config/App.xcconfig"
i13_pbx "$D/App.xcodeproj" '' '' '' '' App.xcconfig App.xcconfig ''
gs_check "i13-inc-5 control, a required include of a missing file keeps the warning" "$D" "$I13" 1

# ===== #2506 the cookie code of Capacitor and Firebase in a synced web build is no app cookie =====
# The yardstick. The report equals the one main gives for the same web app without Capacitor and Firebase in it.
CAP_GET='async getCookies(){let e=document.cookie,t={};return e.split(";").forEach(i=>{if(i.length<=0)return;let[s,n]=i.replace(/=/,"CAP_COOKIE").split("CAP_COOKIE");s=F(s).trim(),n=F(n).trim(),t[s]=n}),t}'
CAP_SET='async setCookie(e){try{let t=H(e.key),i=H(e.value),s=e.expires?`; expires=${e.expires.replace("expires=","")}`:"",n=(e.path||"/").replace("path=",""),o=e.url!=null&&e.url.length>0?`domain=${e.url}`:"";document.cookie=`${t}=${i||""}${s}; path=${n}; ${o};`}catch(t){return Promise.reject(t)}}'
CAP_DEL='async deleteCookie(e){try{document.cookie=`${e.key}=; Max-Age=0`}catch(t){return Promise.reject(t)}}'
CAP_CLEAR='async clearCookies(){try{let e=document.cookie.split(";")||[];for(let t of e)document.cookie=t.replace(/^ +/,"").replace(/=.*/,`=;expires=${new Date().toUTCString()};path=/`)}catch(e){return Promise.reject(e)}}'
CAP_ALL='async clearAllCookies(){try{await this.clearCookies()}catch(e){return Promise.reject(e)}}'
cap_class() { printf 'S=class extends C{%s},I=k("CapacitorCookies",{web:()=>new S});' "$1"; }
CAP_WEB="$(cap_class "$CAP_GET$CAP_SET$CAP_DEL$CAP_CLEAR$CAP_ALL")"  # esbuild output of @capacitor/core 8
FB_WEB='ee=()=>{if(typeof document>"u")return;let t;try{t=document.cookie.match(/__FIREBASE_DEFAULTS__=([^;]+)/)}catch{return}let e=t&&g(t[1]);return e?JSON.parse(e):void 0};'
CAP_JS=ios/App/App/public/assets/app-abc.js
mk_cap_web() {  # a Capacitor app whose synced web build holds $1, at $2 when given
  local d f; d="$(mktemp -d)"; f="$d/${2:-$CAP_JS}"; mkdir -p "$d/src" "$d/ios/App/App" "${f%/*}"
  printf '{"name":"x","dependencies":{"@capacitor/core":"^8.0.0"}}' > "$d/package.json"
  printf '{"appId":"a.b","webDir":"dist"}' > "$d/capacitor.config.json"
  printf 'console.log("ready");\n' > "$d/src/main.js"
  printf '%s\n' "$1" > "$f"
  echo "$d"
}
cap_web_at() {  # name, expect (file:line the finding names, or 0 for silent), app
  OUT="$(bash "$GUARD" "$3" 2>&1)"
  if [ "$2" = 0 ]; then ! grep -q 'WEB-COOKIE-CONSENT' <<<"$OUT" && ok "$1" || bad "$1"
  else grep -qxF "      file. $2" <<<"$(grep -A1 'WEB-COOKIE-CONSENT' <<<"$OUT")" && ok "$1" || bad "$1"; fi
  rm -rf "$3"
}
cap_web_at "2506-1 the CapacitorCookies web plugin in the synced iOS build is no app cookie" 0 "$(mk_cap_web "$CAP_WEB")"
cap_web_at "2506-2 the same plugin in the synced Android build is no app cookie" 0 "$(mk_cap_web "$CAP_WEB" android/app/src/main/assets/public/app.js)"
cap_web_at "2506-3 the Firebase defaults reader is no app cookie" 0 "$(mk_cap_web "$FB_WEB$CAP_WEB")"
low() { printf '%s' "$1" | sed -e 's/^async //' -e 's/{/{return a(this,null,function*(){/' -e 's/await/yield/' -e 's/$/)}/'; }  # esbuild for an older target
cap_web_at "2506-4 the plugin with async lowered to generators is no app cookie" 0 "$(mk_cap_web "$(cap_class "$(low "$CAP_GET")$(low "$CAP_SET")$(low "$CAP_DEL")$(low "$CAP_CLEAR")$(low "$CAP_ALL")")")"
D="$(mk_cap_web "$CAP_WEB")"; printf 'let a = 1;\ndocument.cookie = "ref=" + a;\n' > "$D/src/track.js"
cap_web_at "2506-5 a cookie the app source sets fires and is the one named" src/track.js:2 "$D"
# A cookie library, a tracker or a stale build has its cookie code in the synced build only.
cap_web_at "2506-6 a cookie beside the plugin in the same chunk fires at its own line" "$CAP_JS:3" "$(mk_cap_web "$FB_WEB
$CAP_WEB
set(e,t){document.cookie=e+\"=\"+t}")"
D="$(mk_cap_web "$CAP_WEB")"; echo 'document.cookie="ph_"+k+"="+v' > "$D/ios/App/App/public/assets/vendor.js"
cap_web_at "2506-7 a cookie in another chunk fires there, not at the plugin" ios/App/App/public/assets/vendor.js:1 "$D"
cap_web_at "2506-8 app code that calls the plugin fires" "$CAP_JS:2" "$(mk_cap_web "$CAP_WEB
I.setCookie({key:\"ref\",value:r});")"
# A shape that is not exactly the framework's is not cut, so the file counts in full.
cap_web_at "2506-9 an extra cookie write in a plugin method fires" "$CAP_JS:1" "$(mk_cap_web "$(cap_class "$CAP_GET$CAP_SET$CAP_DEL$CAP_CLEAR${CAP_ALL/try/document.cookie=\"_id=1\";try}")")"
cap_web_at "2506-10 a class without the last method fires" "$CAP_JS:1" "$(mk_cap_web "$(cap_class "$CAP_GET$CAP_SET$CAP_DEL$CAP_CLEAR")")"
cap_web_at "2506-11 a sixth method in the class fires" "$CAP_JS:1" "$(mk_cap_web "$(cap_class "$CAP_GET$CAP_SET$CAP_DEL$CAP_CLEAR${CAP_ALL}track(){}")")"
cap_web_at "2506-12 a method that sets another cookie fires" "$CAP_JS:1" "$(mk_cap_web "$(cap_class "$CAP_GET$CAP_SET${CAP_DEL/=; Max-Age=0/=1; Max-Age=9}$CAP_CLEAR$CAP_ALL")")"
cap_web_at "2506-13 the same methods outside a class fire" "$CAP_JS:1" "$(mk_cap_web "${CAP_WEB/class extends C/}")"
cap_web_at "2506-14 a slash the reader cannot place fires" "$CAP_JS:1" "$(mk_cap_web "$(cap_class "$(printf '%s' "$CAP_GET" | sed 's#length<=0#length/2<=0#')$CAP_SET$CAP_DEL$CAP_CLEAR$CAP_ALL")")"
cap_web_at "2506-15 a read of another cookie fires" "$CAP_JS:1" "$(mk_cap_web "${FB_WEB/__FIREBASE_DEFAULTS__/__session}")"
cap_web_at "2506-16 the plugin outside a synced build fires, as on main" www/app.js:1 "$(mk_cap_web "$CAP_WEB" www/app.js)"
D="$(mk_cap_web "$CAP_WEB")"; echo '<html></html>' > "$D/ios/App/App/public/index.html"
OUT="$(cd "$D/ios/App/App" && bash "$GUARD" . 2>&1)"
! grep -q 'WEB-COOKIE-CONSENT' <<<"$OUT" && ok "2506-17 a scan from inside the native folder cuts the plugin" || bad "2506-17 a scan from inside the native folder cuts the plugin"
rm -rf "$D"
D="$(mk_cap_web "$CAP_WEB")"; printf '{"packages":{"node_modules/js-cookie":{"version":"3.0.5"}}}\n' > "$D/package-lock.json"
cap_web_at "2506-18 a cookie name only in the lockfile stays silent" 0 "$D"
D="$(mk_cap_web "$CAP_WEB")"; mkdir "$D.bin"; printf '#!/bin/sh\nexit 1\n' > "$D.bin/python3"; chmod +x "$D.bin/python3"
OUT="$(PATH="$D.bin:$PATH" bash "$GUARD" "$D" 2>&1)"
grep -qF "file. $CAP_JS:1" <<<"$(grep -A1 'WEB-COOKIE-CONSENT' <<<"$OUT")" && ok "2506-19 without a working python3 the file counts in full" || bad "2506-19 without a working python3 the file counts in full"
rm -rf "$D" "$D.bin"
for CAP_OUT in ':' 'echo hello'; do
  D="$(mk_cap_web "$CAP_WEB")"; mkdir "$D.bin"; printf '#!/bin/sh\n%s\n' "$CAP_OUT" > "$D.bin/python3"; chmod +x "$D.bin/python3"
  OUT="$(PATH="$D.bin:$PATH" bash "$GUARD" "$D" 2>&1)"
  grep -qxF "      file. $CAP_JS:1" <<<"$(grep -A1 'WEB-COOKIE-CONSENT' <<<"$OUT")" && ok "2506-20 a python3 that runs only [$CAP_OUT] counts the file in full" || bad "2506-20 a python3 that runs only [$CAP_OUT] counts the file in full"
  rm -rf "$D" "$D.bin"
done
cap_web_at "2506-21 a deleteCookie that writes its own cookie name fires" "$CAP_JS:1" "$(mk_cap_web "$(cap_class "$CAP_GET$CAP_SET${CAP_DEL/\`\$\{e.key\}=; Max-Age=0\`/\"_track=\"+u()+\"=; Max-Age=0; path=/\"}$CAP_CLEAR$CAP_ALL")")"
cap_web_at "2506-22 a setCookie that writes its own cookie name fires" "$CAP_JS:1" "$(mk_cap_web "$(cap_class "$CAP_GET${CAP_SET/document.cookie=\`\$\{t\}=/document.cookie=\`_fbp_\$\{t\}=}$CAP_DEL$CAP_CLEAR$CAP_ALL")")"
# Each unclosed class once cost a read to the end of the file, minutes for this one.
SECONDS=0; cap_web_at "2506-23 a file of unclosed classes still fires" "$CAP_JS:1" "$(mk_cap_web "$(awk 'BEGIN { for (i = 0; i < 12000; i++) printf "class A{getCookies(){"; print "document.cookie=1" }')")"
[ "$SECONDS" -lt 120 ] && ok "2506-24 a file of unclosed classes does not stall the scan" || bad "2506-24 a file of unclosed classes does not stall the scan ($SECONDS s)"

# ===== Issue 2431. Build output and tool caches never ship, so they are not app source. =====
# Lockfiles stay in the scan. Only the checks that read their dependency metadata as app code skip them.
for VD in grafana-data graphify-out .superpowers .next dist-dev; do
  D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"
  mkdir -p "$D/$VD/deep"; printf 'document.cookie = "a=1";\n' > "$D/$VD/deep/plugin.js"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'WEB-COOKIE-CONSENT' <<<"$OUT" && bad "2431-1 a cookie write under $VD is not app source" || ok "2431-1 a cookie write under $VD is not app source"
  rm -rf "$D"
done
# The control: the same cookie write in app source still fires.
D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf 'document.cookie = "a=1";\n' > "$D/app.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-COOKIE-CONSENT' <<<"$OUT" && ok "2431-2 the same cookie write in app source still fires" || bad "2431-2 the same cookie write in app source still fires"
rm -rf "$D"
# A funding field in a lockfile is dependency metadata, not an in-app donation link.
D="$(mktemp -d)"; mkdir -p "$D/app/src/main"
printf '<manifest/>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 35 } }\n' > "$D/app/build.gradle"
printf '{"packages":{"x":{"funding":["https://github.com/sponsors/y"]}}}\n' > "$D/package-lock.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-PAYMENTS-DONATION-LINK' <<<"$OUT" && bad "2431-3 a lockfile funding field is not an in-app donation link" || ok "2431-3 a lockfile funding field is not an in-app donation link"
rm -rf "$D"
# The control: a donation URL in app code still fires, and package.json still counts as a manifest.
D="$(mktemp -d)"; mkdir -p "$D/app/src/main"
printf '<manifest/>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 35 } }\n' > "$D/app/build.gradle"
printf 'val url = "https://github.com/sponsors/me"\n' > "$D/Donate.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'GOOGLE-PAYMENTS-DONATION-LINK' <<<"$OUT" && ok "2431-4 the same donation URL in app source still fires" || bad "2431-4 the same donation URL in app source still fires"
rm -rf "$D"
# With a lockfile funding field next to it, the finding names the app file, never the lockfile.
D="$(mktemp -d)"; mkdir -p "$D/app/src/main"
printf '<manifest/>' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { defaultConfig { targetSdkVersion 35 } }\n' > "$D/app/build.gradle"
printf '{"packages":{"x":{"funding":["https://github.com/sponsors/y"]}}}\n' > "$D/package-lock.json"
printf 'val url = "https://github.com/sponsors/me"\n' > "$D/Donate.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'file[.] Donate[.]kt' <<<"$(grep -A1 'GOOGLE-PAYMENTS-DONATION-LINK' <<<"$OUT")" && ok "2431-5 the donation finding names the app file, not the lockfile" || bad "2431-5 the donation finding names the app file, not the lockfile"
rm -rf "$D"
# A tracker named in lockfile metadata is not a tracker the web app loads. The same name in app code still fires.
D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf '{"name":"w"}\n' > "$D/package.json"
printf '{"packages":{"node_modules/x":{"resolved":"https://r/google-analytics"}}}\n' > "$D/package-lock.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-TRACKING-TECHNOLOGIES' <<< "$OUT" && bad "2431-6 a tracker in a lockfile is not a loaded tracker" || ok "2431-6 a tracker in a lockfile is not a loaded tracker"
printf 'gtag("config", "G-1");\n' > "$D/app.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-TRACKING-TECHNOLOGIES' <<< "$OUT" && ok "2431-7 the same tracker in app source still fires" || bad "2431-7 the same tracker in app source still fires"
rm -rf "$D"
# Lockfiles stay readable for the native module check. An Expo app often names expo-file-system only there.
D="$(mktemp -d)"; printf '{"dependencies":{"expo":"51.0.0","react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/package.json"
printf '{"packages":{"node_modules/expo":{"dependencies":{"expo-file-system":"17.0.0"}}}}\n' > "$D/package-lock.json"
mkdir -p "$D/ios/App.xcodeproj"; printf '{\n}\n' > "$D/ios/App.xcodeproj/project.pbxproj"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'CRITICAL[]] RN-PRIVACY-MANIFEST-MISSING' <<< "$OUT" && ok "2431-8 a module named only in the lockfile still needs a privacy manifest" || bad "2431-8 a module named only in the lockfile still needs a privacy manifest"
rm -rf "$D"

# A registry URL or a funding field in a lockfile is dependency metadata, never a release string.
D="$(mktemp -d)"; printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/package.json"
mkdir -p "$D/ios/App.xcodeproj"; printf '{\n}\n' > "$D/ios/App.xcodeproj/project.pbxproj"
printf '{"packages":{"node_modules/x":{"resolved":"http://localhost:4873/x/-/x-1.tgz"}}}\n' > "$D/package-lock.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-2.1-STAGING-BACKEND' <<< "$OUT" && bad "2431-9 a lockfile registry URL is not a staging backend" || ok "2431-9 a lockfile registry URL is not a staging backend"
printf 'const API = "http://localhost:4873/api";\n' > "$D/App.tsx"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-2.1-STAGING-BACKEND' <<< "$OUT" && ok "2431-10 the same host in app source still fires" || bad "2431-10 the same host in app source still fires"
grep -q 'file[.] App[.]tsx' <<<"$(grep -A1 'APPLE-2.1-STAGING-BACKEND' <<<"$OUT")" && ok "2431-11 the staging finding names the app file" || bad "2431-11 the staging finding names the app file"
rm -rf "$D"
D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf '{"name":"w"}\n' > "$D/package.json"
printf '{"packages":{"node_modules/x":{"funding":"https://example.com/fund"}}}\n' > "$D/package-lock.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'BOTH-PLACEHOLDER' <<< "$OUT" && bad "2431-12 a lockfile funding URL is not placeholder content" || ok "2431-12 a lockfile funding URL is not placeholder content"
printf '<p>Write to hello@example.com</p>\n' > "$D/about.html"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'BOTH-PLACEHOLDER' <<< "$OUT" && ok "2431-13 the same placeholder in app source still fires" || bad "2431-13 the same placeholder in app source still fires"
rm -rf "$D"
# Every lockfile name, not only package-lock.json, is dependency metadata.
for LK in npm-shrinkwrap.json pnpm-lock.yaml; do
  D="$(mktemp -d)"; printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/package.json"
  mkdir -p "$D/ios/App.xcodeproj"; printf '{\n}\n' > "$D/ios/App.xcodeproj/project.pbxproj"
  printf '{"packages":{"node_modules/x":{"resolved":"http://localhost:4873/x/-/x-1.tgz"}}}\n' > "$D/$LK"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'APPLE-2.1-STAGING-BACKEND' <<< "$OUT" && bad "2431-14 a $LK registry URL is not a staging backend" || ok "2431-14 a $LK registry URL is not a staging backend"
  rm -rf "$D"
done
# Build output nested below the root is skipped too, and a real src/dist-dev source folder is not.
D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"
mkdir -p "$D/apps/web/dist-dev"; printf 'document.cookie = "a=1";\n' > "$D/apps/web/dist-dev/chunk.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && bad "2431-15 nested dist-dev output is not app source" || ok "2431-15 nested dist-dev output is not app source"
mkdir -p "$D/src/dist-dev"; printf 'document.cookie = "a=1";\n' > "$D/src/dist-dev/api.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && ok "2431-16 a src/dist-dev source folder is still read" || bad "2431-16 a src/dist-dev source folder is still read"
rm -rf "$D"
# An app cached under a tool folder is not discovered and scanned as a second app.
D="$(mktemp -d)"; printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/package.json"
mkdir -p "$D/ios/App.xcodeproj"; printf '{\n}\n' > "$D/ios/App.xcodeproj/project.pbxproj"
B="$D/.superpowers/baseline"; mkdir -p "$B/ios/App.xcodeproj" "$B/android"; printf '{\n}\n' > "$B/ios/App.xcodeproj/project.pbxproj"
printf '{"expo":{"name":"cached"}}\n' > "$B/app.json"
printf '{"dependencies":{"expo":"51.0.0","react-native":"0.74.0","react":"18.2.0"}}\n' > "$B/package.json"
printf 'const API = "http://localhost:4873/api";\n' > "$B/App.tsx"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -qE 'APPLE-2.1-STAGING-BACKEND|[.]superpowers' <<< "$OUT" && bad "2431-17 an app cached under .superpowers is not scanned" || ok "2431-17 an app cached under .superpowers is not scanned"
rm -rf "$D"
# A nested src/dist-dev is source too, not build output.
D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"
mkdir -p "$D/apps/web/src/dist-dev"; printf 'document.cookie = "a=1";\n' > "$D/apps/web/src/dist-dev/api.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && ok "2431-18 a nested src/dist-dev source folder is still read" || bad "2431-18 a nested src/dist-dev source folder is still read"
rm -rf "$D"
# Every lockfile name is skipped by the donation and tracking checks too, not only the release-string checks.
for LK in npm-shrinkwrap.json pnpm-lock.yaml; do
  D="$(mktemp -d)"; mkdir -p "$D/app/src/main"
  printf '<manifest/>' > "$D/app/src/main/AndroidManifest.xml"
  printf 'android { defaultConfig { targetSdkVersion 35 } }\n' > "$D/app/build.gradle"
  printf '{"packages":{"x":{"funding":["https://github.com/sponsors/y"]}}}\n' > "$D/$LK"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'GOOGLE-PAYMENTS-DONATION-LINK' <<< "$OUT" && bad "2431-19 a $LK funding field is not a donation link" || ok "2431-19 a $LK funding field is not a donation link"
  rm -rf "$D"
  D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf '{"name":"w"}\n' > "$D/package.json"
  printf '{"packages":{"node_modules/x":{"resolved":"https://r/google-analytics"}}}\n' > "$D/$LK"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'WEB-TRACKING-TECHNOLOGIES' <<< "$OUT" && bad "2431-20 a tracker in $LK is not a loaded tracker" || ok "2431-20 a tracker in $LK is not a loaded tracker"
  rm -rf "$D"
done
# A cache folder that is a symlink to a cached app is not scanned as a second app either.
D="$(mktemp -d)"; X="$(mktemp -d)"; printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/package.json"
mkdir -p "$D/ios/App.xcodeproj"; printf '{\n}\n' > "$D/ios/App.xcodeproj/project.pbxproj"
mkdir -p "$X/ios/App.xcodeproj" "$X/android"; printf '{\n}\n' > "$X/ios/App.xcodeproj/project.pbxproj"
printf '{"expo":{"name":"cached"}}\n' > "$X/app.json"
printf '{"dependencies":{"expo":"51.0.0","react-native":"0.74.0","react":"18.2.0"}}\n' > "$X/package.json"
printf 'const API = "http://localhost:4873/api";\n' > "$X/App.tsx"
ln -s "$X" "$D/.superpowers"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -qE 'APPLE-2.1-STAGING-BACKEND|[.]superpowers' <<< "$OUT" && bad "2431-21 a symlinked .superpowers cache is not scanned" || ok "2431-21 a symlinked .superpowers cache is not scanned"
rm -rf "$D" "$X"
# A privacy manifest in a cache folder is neither the app's own manifest nor one to validate.
D="$(mk_rr_ios '' 'let d = UserDefaults.standard')"
rm -f "$D/App/PrivacyInfo.xcprivacy"
mkdir -p "$D/.superpowers/baseline"; printf '%s' "$PLIST_EMPTY" > "$D/.superpowers/baseline/PrivacyInfo.xcprivacy"
rr_run "$D"
rr_has 'APPLE-PRIVACY-MANIFEST-MISSING' && ok "2431-22 a cached privacy manifest does not vouch for the app" || bad "2431-22 a cached privacy manifest does not vouch for the app"
printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>NSPrivacyTracking</key><true/></dict></plist>' > "$D/.superpowers/baseline/PrivacyInfo.xcprivacy"
rr_run "$D"
rr_has 'APPLE-ITMS-91064-TRACKING-NO-DOMAINS' && bad "2431-23 a cached privacy manifest is not validated" || ok "2431-23 a cached privacy manifest is not validated"
rm -rf "$D"
# A Flutter project cached under a tool folder does not make the scanned project a Flutter app.
D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf '{"name":"w"}\n' > "$D/package.json"
mkdir -p "$D/.superpowers/baseline/ios" "$D/.superpowers/baseline/lib"
printf 'name: cached\ndependencies:\n  flutter:\n    sdk: flutter\n' > "$D/.superpowers/baseline/pubspec.yaml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'Flutter=1' <<< "$OUT" && bad "2431-24 a cached pubspec does not make the project a Flutter app" || ok "2431-24 a cached pubspec does not make the project a Flutter app"
rm -rf "$D"
# Consent words in a lockfile are not consent handling in the app.
D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf '{"name":"w"}\n' > "$D/package.json"
printf 'gtag("config", "G-1");\n' > "$D/app.js"
printf '{"packages":{"node_modules/optOutTracking":{"version":"1.0.0"}}}\n' > "$D/package-lock.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-TRACKING-TECHNOLOGIES' <<< "$OUT" && ok "2431-25 consent words in a lockfile do not hide a tracker" || bad "2431-25 consent words in a lockfile do not hide a tracker"
rm -rf "$D"
# A build cache that imports package.json does not make package.json ship.
D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"
printf '{"name":"w","homepage":"https://example.com"}\n' > "$D/package.json"
mkdir -p "$D/.next"; printf 'import p from "../package.json";\nexport default p;\n' > "$D/.next/cache.mjs"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'BOTH-PLACEHOLDER' <<< "$OUT" && bad "2431-26 an importer under .next does not ship package.json" || ok "2431-26 an importer under .next does not ship package.json"
rm -rf "$D"
# A dist-dev nested below src/dist-dev is still output, a symlink to a cached app included.
D="$(mktemp -d)"; X="$(mktemp -d)"; printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/package.json"
mkdir -p "$D/ios/App.xcodeproj"; printf '{\n}\n' > "$D/ios/App.xcodeproj/project.pbxproj"
mkdir -p "$X/ios/App.xcodeproj" "$X/android"; printf '{\n}\n' > "$X/ios/App.xcodeproj/project.pbxproj"
printf '{"expo":{"name":"cached"}}\n' > "$X/app.json"
printf '{"dependencies":{"expo":"51.0.0","react-native":"0.74.0","react":"18.2.0"}}\n' > "$X/package.json"
printf 'const API = "http://localhost:4873/api";\n' > "$X/App.tsx"
mkdir -p "$D/src/dist-dev/tools"; ln -s "$X" "$D/src/dist-dev/tools/dist-dev"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -qE 'APPLE-2.1-STAGING-BACKEND|tools/dist-dev' <<< "$OUT" && bad "2431-27 a dist-dev symlink below src/dist-dev is not scanned" || ok "2431-27 a dist-dev symlink below src/dist-dev is not scanned"
rm -rf "$D" "$X"
# A build cache that imports a test file does not make that test file ship.
D="$(mktemp -d)"; printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/package.json"
mkdir -p "$D/ios/App.xcodeproj" "$D/src" "$D/.next"; printf '{\n}\n' > "$D/ios/App.xcodeproj/project.pbxproj"
printf 'export const ok = 1;\n' > "$D/src/App.tsx"
printf 'export const api = "http://localhost:4873/api";\n' > "$D/src/helper.test.ts"
printf 'import "../src/helper.test.ts";\n' > "$D/.next/cache.mjs"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-2.1-STAGING-BACKEND' <<< "$OUT" && bad "2431-28 a test file imported only from .next does not ship" || ok "2431-28 a test file imported only from .next does not ship"
rm -rf "$D"
# A native project cached below a candidate folder does not make it an app root.
D="$(mktemp -d)"; printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/package.json"
mkdir -p "$D/ios/App.xcodeproj"; printf '{\n}\n' > "$D/ios/App.xcodeproj/project.pbxproj"
mkdir -p "$D/apps/fake/ios/.next/App.xcodeproj"; printf 'com.apple.product-type.application\n' > "$D/apps/fake/ios/.next/App.xcodeproj/project.pbxproj"
printf '<plist/>' > "$D/apps/fake/ios/.next/Info.plist"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -qE 'app roots|apps/fake' <<< "$OUT" && bad "2431-29 a cached native project does not make an app root" || ok "2431-29 a cached native project does not make an app root"
rm -rf "$D"
# Scanning a folder named src keeps a dist-dev app inside it, the same exception src/dist-dev has.
D="$(mktemp -d)"; X="$(mktemp -d)"; mkdir -p "$D/src/ios/App.xcodeproj"; printf '{\n}\n' > "$D/src/ios/App.xcodeproj/project.pbxproj"
printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/src/package.json"
mkdir -p "$X/ios/App.xcodeproj" "$X/android"; printf '{\n}\n' > "$X/ios/App.xcodeproj/project.pbxproj"
printf '{"expo":{"name":"real"}}\n' > "$X/app.json"
printf '{"dependencies":{"expo":"51.0.0","react-native":"0.74.0","react":"18.2.0"}}\n' > "$X/package.json"
printf 'const API = "http://localhost:4873/api";\n' > "$X/App.tsx"
ln -s "$X" "$D/src/dist-dev"
OUT="$(bash "$GUARD" "$D/src" 2>&1)"
grep -q 'APPLE-2.1-STAGING-BACKEND' <<< "$OUT" && ok "2431-30 scanning a folder named src still scans its dist-dev app" || bad "2431-30 scanning a folder named src still scans its dist-dev app"
rm -rf "$D" "$X"
# Scanning src by a relative path keeps a dist-dev app inside it.
D="$(mktemp -d)"; X="$(mktemp -d)"; mkdir -p "$D/src/ios/App.xcodeproj"; printf '{\n}\n' > "$D/src/ios/App.xcodeproj/project.pbxproj"
printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/src/package.json"
mkdir -p "$X/ios/App.xcodeproj" "$X/android"; printf '{\n}\n' > "$X/ios/App.xcodeproj/project.pbxproj"
printf '{"expo":{"name":"real"}}\n' > "$X/app.json"
printf '{"dependencies":{"expo":"51.0.0","react-native":"0.74.0","react":"18.2.0"}}\n' > "$X/package.json"
printf 'const API = "http://localhost:4873/api";\n' > "$X/App.tsx"
ln -s "$X" "$D/src/dist-dev"
OUT="$(cd "$D/src" && bash "$GUARD" . 2>&1)"
grep -q 'APPLE-2.1-STAGING-BACKEND' <<< "$OUT" && ok "2431-31 scanning src as . still scans its dist-dev app" || bad "2431-31 scanning src as . still scans its dist-dev app"
rm -rf "$D" "$X"
# A lockfile entry naming node_modules/package is not an import of package.json.
D="$(mktemp -d)"; mkdir -p "$D/ios/App.xcodeproj"; printf '{\n}\n' > "$D/ios/App.xcodeproj/project.pbxproj"
printf '{"homepage":"https://example.com","dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/package.json"
printf '{"packages":{"node_modules/package":{"version":"1.0.0"}}}\n' > "$D/package-lock.json"
printf 'export const ok = 1;\n' > "$D/App.tsx"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'BOTH-PLACEHOLDER' <<< "$OUT" && bad "2431-32 a lockfile entry does not ship package.json" || ok "2431-32 a lockfile entry does not ship package.json"
rm -rf "$D"
# A cached Podfile, C file or Gradle file is not the app's.
for VD in grafana-data graphify-out .superpowers .next dist-dev; do
  D="$(mktemp -d)"; mkdir -p "$D/ios/App.xcodeproj" "$D/$VD/baseline" "$D/$VD/x"; printf '{\n}\n' > "$D/ios/App.xcodeproj/project.pbxproj"
  printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/package.json"; printf 'export const ok = 1;\n' > "$D/App.tsx"
  printf "platform :ios, '9.0'\n" > "$D/$VD/baseline/Podfile"
  printf 'int f(void) { return inet_addr("1.2.3.4"); }\n' > "$D/$VD/x/a.c"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' <<< "$OUT" && bad "2431-33 a Podfile cached in $VD is not read" || ok "2431-33 a Podfile cached in $VD is not read"
  grep -q 'APPLE-2.5.5-IPV4-ONLY-NETWORKING' <<< "$OUT" && bad "2431-34 a C file cached in $VD is not read" || ok "2431-34 a C file cached in $VD is not read"
  rm -rf "$D"
done
D="$(mktemp -d)"; mkdir -p "$D/app/src/main" "$D/.superpowers/b"
printf 'android {\n  buildTypes { release { } }\n}\n' > "$D/app/build.gradle"
printf '<manifest package="a.b"/>\n' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { buildTypes { release { minifyEnabled true } } }\n' > "$D/.superpowers/b/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'ANDROID-R8-OPTIMIZATION-MISSING' <<< "$OUT" && ok "2431-35 a cached Gradle file does not hide a missing R8 setting" || bad "2431-35 a cached Gradle file does not hide a missing R8 setting"
rm -rf "$D"
# A cached React import does not turn a separate native app into an embedded host.
D="$(mktemp -d)"; mkdir -p "$D/ios/App" "$D/native/Legacy/Legacy.xcodeproj" "$D/native/Legacy/Legacy" "$D/native/Legacy/.superpowers/baseline"
printf '{"expo":{"name":"root"}}' > "$D/app.json"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/Info.plist"
printf 'X=1;\n' > "$D/native/Legacy/Legacy.xcodeproj/project.pbxproj"
printf '<plist><dict></dict></plist>' > "$D/native/Legacy/Legacy/Info.plist"
printf 'import React\n' > "$D/native/Legacy/.superpowers/baseline/Cached.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q "^App\. $D/native/Legacy$" <<< "$OUT" && ok "2431-36 a cached React import does not hide a separate native app" || bad "2431-36 a cached React import does not hide a separate native app"
rm -rf "$D"
# Consent evidence counts mid-line too, so a named consent function clears the tracking check.
D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"
printf 'export function consentTracking() {}\ngtag("config", "G-1");\n' > "$D/app.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-TRACKING-TECHNOLOGIES' <<< "$OUT" && bad "2431-37 a consent function clears the tracking check" || ok "2431-37 a consent function clears the tracking check"
rm -rf "$D"
# The app's own minifyEnabled true still clears the R8 check, so find_tree has not stopped seeing the tree.
D="$(mktemp -d)"; mkdir -p "$D/app/src/main" "$D/.superpowers/b"
printf 'android {\n  buildTypes { release { minifyEnabled true } }\n}\n' > "$D/app/build.gradle"
printf '<manifest package="a.b"/>\n' > "$D/app/src/main/AndroidManifest.xml"
printf 'android { buildTypes { release { } } }\n' > "$D/.superpowers/b/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'ANDROID-R8-OPTIMIZATION-MISSING' <<< "$OUT" && bad "2431-38 the app's own minifyEnabled true still clears the R8 check" || ok "2431-38 the app's own minifyEnabled true still clears the R8 check"
rm -rf "$D"
# A cached React import in dist-dev does not hide a separate native app either.
D="$(mktemp -d)"; mkdir -p "$D/ios/App" "$D/native/Legacy/Legacy.xcodeproj" "$D/native/Legacy/Legacy" "$D/native/Legacy/dist-dev"
printf '{"expo":{"name":"root"}}' > "$D/app.json"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/Info.plist"
printf 'X=1;\n' > "$D/native/Legacy/Legacy.xcodeproj/project.pbxproj"
printf '<plist><dict></dict></plist>' > "$D/native/Legacy/Legacy/Info.plist"
printf 'import React\n' > "$D/native/Legacy/dist-dev/Cached.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q "^App\. $D/native/Legacy$" <<< "$OUT" && ok "2431-39 a cached React import in dist-dev does not hide a separate native app" || bad "2431-39 a cached React import in dist-dev does not hide a separate native app"
# A cached Android manifest does not stop that iOS app splitting off when the root has no Android folder.
mkdir -p "$D/native/Legacy/.next"; printf '<manifest package="c.d"/>\n' > "$D/native/Legacy/.next/AndroidManifest.xml"; rm -f "$D/native/Legacy/dist-dev/Cached.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q "^App\. $D/native/Legacy$" <<< "$OUT" && ok "2431-40 a cached Android manifest does not keep a separate iOS app pooled" || bad "2431-40 a cached Android manifest does not keep a separate iOS app pooled"
rm -rf "$D"
# The app's own Podfile and C files are still read, in a normal app and when src/dist-dev is the scanned folder.
for sub in "" "src/dist-dev"; do
  D="$(mktemp -d)"; A="$D/$sub"; mkdir -p "$A/ios/App.xcodeproj" "$A/native"
  printf '{\n}\n' > "$A/ios/App.xcodeproj/project.pbxproj"
  printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$A/package.json"; printf 'export const ok = 1;\n' > "$A/App.tsx"
  printf "platform :ios, '9.0'\n" > "$A/ios/Podfile"
  printf 'int f(void) { return inet_addr("1.2.3.4"); }\n' > "$A/native/a.c"
  OUT="$(cd "$D" && bash "$GUARD" "${sub:-.}" 2>&1)"
  grep -q 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' <<< "$OUT" && ok "2431-41 the app's own Podfile is still read (${sub:-root})" || bad "2431-41 the app's own Podfile is still read (${sub:-root})"
  grep -q 'APPLE-2.5.5-IPV4-ONLY-NETWORKING' <<< "$OUT" && ok "2431-42 the app's own C file is still read (${sub:-root})" || bad "2431-42 the app's own C file is still read (${sub:-root})"
  rm -rf "$D"
done
# No lockfile name counts as an import of package.json.
for lock in package-lock.json npm-shrinkwrap.json pnpm-lock.yaml; do
  D="$(mktemp -d)"; mkdir -p "$D/ios/App.xcodeproj"; printf '{\n}\n' > "$D/ios/App.xcodeproj/project.pbxproj"
  printf '{"homepage":"https://example.com","dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/package.json"
  printf '{"packages":{"node_modules/package":{"version":"1.0.0"}}}\n' > "$D/$lock"
  printf 'export const ok = 1;\n' > "$D/App.tsx"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'BOTH-PLACEHOLDER' <<< "$OUT" && bad "2431-43 $lock does not ship package.json" || ok "2431-43 $lock does not ship package.json"
  rm -rf "$D"
done
# The scanned folder is read even when it is named like a cache, by any path form, and with glob characters in the path.
mk_cache_named_app() {  # $1 dir to fill
  mkdir -p "$1/ios/App.xcodeproj"; printf '{\n}\n' > "$1/ios/App.xcodeproj/project.pbxproj"
  printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$1/package.json"; printf 'export const ok = 1;\n' > "$1/App.tsx"
  printf "platform :ios, '9.0'\n" > "$1/ios/Podfile"
}
P="$(mktemp -d)"; mkdir -p "$P/project[1]/.next"; mk_cache_named_app "$P/project[1]/.next"
for form in abs slash rel dot; do
  case "$form" in
    abs) OUT="$(bash "$GUARD" "$P/project[1]/.next" 2>&1)" ;;
    slash) OUT="$(bash "$GUARD" "$P/project[1]/.next/" 2>&1)" ;;
    rel) OUT="$(cd "$P" && bash "$GUARD" "project[1]/.next" 2>&1)" ;;
    dot) OUT="$(cd "$P/project[1]/.next" && bash "$GUARD" . 2>&1)" ;;
  esac
  grep -q 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' <<< "$OUT" && ok "2431-44 a scanned folder named .next is read ($form)" || bad "2431-44 a scanned folder named .next is read ($form)"
done
rm -rf "$P"
# A linked app whose target folder is named dist-dev is read in full.
D="$(mktemp -d)"; X="$(mktemp -d)"; mkdir -p "$X/dist-dev"; mk_cache_named_app "$X/dist-dev"
mkdir -p "$D/apps/web" "$D/apps/other"; printf '{"name":"root","workspaces":["apps/*"]}\n' > "$D/package.json"
printf '<html></html>\n' > "$D/apps/web/index.html"; printf '{"name":"web"}\n' > "$D/apps/web/package.json"
ln -s "$X/dist-dev" "$D/apps/mobile"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' <<< "$OUT" && ok "2431-45 a linked app whose target is named dist-dev is read in full" || bad "2431-45 a linked app whose target is named dist-dev is read in full"
rm -rf "$D" "$X"
# The pooled pass over a root named like a cache still reads that root.
P="$(mktemp -d)"; D="$P/.next"; mkdir -p "$D/ios/App" "$D/android/app/src/main" "$D/native/Legacy/app/src/main"
printf '{"expo":{"name":"root"}}' > "$D/app.json"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$D/ios/App/Info.plist"
printf 'apply plugin: "com.android.application"\nandroid { buildTypes { release { minifyEnabled true } } }\n' > "$D/android/app/build.gradle"
printf '<manifest package="a.b"/>\n' > "$D/android/app/src/main/AndroidManifest.xml"
printf 'apply plugin: "com.android.application"\nandroid { buildTypes { release { minifyEnabled true } } }\n' > "$D/native/Legacy/app/build.gradle"
printf '<manifest package="c.d"/>\n' > "$D/native/Legacy/app/src/main/AndroidManifest.xml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'ANDROID-R8-OPTIMIZATION-MISSING' <<< "$OUT" && bad "2431-46 the pooled pass over a cache-named root still reads its Gradle files" || ok "2431-46 the pooled pass over a cache-named root still reads its Gradle files"
rm -rf "$P"
# Scanning src as . keeps an ordinary dist-dev folder inside it.
D="$(mktemp -d)"; mkdir -p "$D/src/ios/App.xcodeproj" "$D/src/dist-dev/ios"; printf '{\n}\n' > "$D/src/ios/App.xcodeproj/project.pbxproj"
printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/src/package.json"; printf 'export const ok = 1;\n' > "$D/src/App.tsx"
printf "platform :ios, '9.0'\n" > "$D/src/dist-dev/ios/Podfile"
OUT="$(cd "$D/src" && bash "$GUARD" . 2>&1)"
grep -q 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' <<< "$OUT" && ok "2431-47 scanning src as . reads an ordinary dist-dev folder" || bad "2431-47 scanning src as . reads an ordinary dist-dev folder"
rm -rf "$D"
# A cookie library a dependency pulls in, named only in the lockfile, is not a cookie write.
D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf 'export const ok = 1;\n' > "$D/app.js"
printf '{"packages":{"node_modules/js-cookie":{"version":"3.0.5"}}}\n' > "$D/package-lock.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && bad "2431-49 a cookie library named only in the lockfile is not a cookie write" || ok "2431-49 a cookie library named only in the lockfile is not a cookie write"
printf 'import Cookies from "js-cookie";\nCookies.set("a", "1");\n' > "$D/app.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'file[.] app[.]js' <<<"$(grep -A1 'WEB-COOKIE-CONSENT' <<<"$OUT")" && ok "2431-50 a real js-cookie use still fires and names the app file" || bad "2431-50 a real js-cookie use still fires and names the app file"
rm -rf "$D"
# Twenty lockfiles carry the same URL, so a finding that read them would name one of them, never the app file.
D="$(mktemp -d)"; mkdir -p "$D/app/src/main"
printf '<manifest/>' > "$D/app/src/main/AndroidManifest.xml"; printf 'android { defaultConfig { targetSdkVersion 35 } }\n' > "$D/app/build.gradle"
for i in $(seq 1 20); do mkdir -p "$D/p$i"; printf '{"packages":{"x":{"funding":["https://github.com/sponsors/y"]}}}\n' > "$D/p$i/package-lock.json"; done
printf 'val url = "https://github.com/sponsors/me"\n' > "$D/app/Donate.kt"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'file[.] app/Donate[.]kt' <<<"$(grep -A1 'GOOGLE-PAYMENTS-DONATION-LINK' <<<"$OUT")" && ok "2431-51 with twenty lockfiles the donation finding still names the app file" || bad "2431-51 with twenty lockfiles the donation finding still names the app file"
rm -rf "$D"
# An ios folder whose only project file sits in a cache is not a second app.
D="$(mktemp -d)"; mkdir -p "$D/mobile/ios/App" "$D/other/ios/.next"
printf '{"expo":{"name":"m"}}' > "$D/mobile/app.json"; printf '<plist/>' > "$D/mobile/ios/App/Info.plist"; printf '<plist/>' > "$D/other/ios/.next/Info.plist"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q '^Apps\. ' <<< "$OUT" && bad "2431-52 an ios folder with only a cached Info.plist is not an app" || ok "2431-52 an ios folder with only a cached Info.plist is not an app"
rm -rf "$D"
# A bare native project under a root Expo app splits off only on files outside caches.
mk_fw_native() {  # $1 root platforms (ios, android or both)
  local d; d="$(mktemp -d)"; mkdir -p "$d/native/Legacy"; printf '{"expo":{"name":"root"}}' > "$d/app.json"
  case "$1" in *ios*) mkdir -p "$d/ios/App"; printf '<plist/>' > "$d/ios/App/Info.plist" ;; esac
  case "$1" in *android*) mkdir -p "$d/android/app/src/main"; printf '<manifest/>' > "$d/android/app/src/main/AndroidManifest.xml" ;; esac
  echo "$d"
}
split() { grep -q "^App\. $1/native/Legacy$" <<< "$OUT"; }
D="$(mk_fw_native ios)"; mkdir -p "$D/native/Legacy/Legacy.xcodeproj" "$D/native/Legacy/.next"
printf 'X=1;\n' > "$D/native/Legacy/Legacy.xcodeproj/project.pbxproj"; printf '<plist/>' > "$D/native/Legacy/.next/Info.plist"
OUT="$(bash "$GUARD" "$D" 2>&1)"
split "$D" && bad "2431-53 a cached Info.plist does not split off a native project" || ok "2431-53 a cached Info.plist does not split off a native project"
rm -rf "$D"
D="$(mk_fw_native ios)"; mkdir -p "$D/native/Legacy/Legacy.xcodeproj" "$D/native/Legacy/Legacy" "$D/native/Legacy/.next/Other.xcodeproj"
printf 'productType = "com.apple.product-type.framework";\n' > "$D/native/Legacy/Legacy.xcodeproj/project.pbxproj"; printf '<plist/>' > "$D/native/Legacy/Legacy/Info.plist"
printf 'productType = "com.apple.product-type.application";\n' > "$D/native/Legacy/.next/Other.xcodeproj/project.pbxproj"
OUT="$(bash "$GUARD" "$D" 2>&1)"
split "$D" && bad "2431-54 a cached application Xcode project does not split off a framework" || ok "2431-54 a cached application Xcode project does not split off a framework"
mkdir -p "$D/native/Legacy/.next/app"; printf "apply plugin: 'com.android.application'\n" > "$D/native/Legacy/.next/app/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"
split "$D" && bad "2431-55 a cached application Gradle file does not split off a framework" || ok "2431-55 a cached application Gradle file does not split off a framework"
rm -rf "$D"
D="$(mk_fw_native android)"; mkdir -p "$D/native/Legacy/src/main" "$D/native/Legacy/.next"
printf "apply plugin: 'com.android.application'\n" > "$D/native/Legacy/build.gradle"; printf '<manifest/>' > "$D/native/Legacy/src/main/AndroidManifest.xml"
printf '<plist/>' > "$D/native/Legacy/.next/Info.plist"
OUT="$(bash "$GUARD" "$D" 2>&1)"
split "$D" && ok "2431-56 a cached Info.plist does not make the root keep an Android project" || bad "2431-56 a cached Info.plist does not make the root keep an Android project"
rm -rf "$D"
D="$(mk_fw_native ios)"; mkdir -p "$D/native/Legacy/Legacy.xcodeproj" "$D/native/Legacy/Legacy" "$D/native/Legacy/.next"
printf 'X=1;\n' > "$D/native/Legacy/Legacy.xcodeproj/project.pbxproj"; printf '<plist/>' > "$D/native/Legacy/Legacy/Info.plist"
printf '<manifest/>' > "$D/native/Legacy/.next/AndroidManifest.xml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
split "$D" && ok "2431-57 a cached AndroidManifest does not make the root keep an Xcode project" || bad "2431-57 a cached AndroidManifest does not make the root keep an Xcode project"
rm -rf "$D"
# With a second app nested under the root, the root pass still skips a cached Gradle file.
D="$(mktemp -d)"; mkdir -p "$D/android/app/src/main" "$D/apps/two/ios/App" "$D/.superpowers/b"
printf '{"expo":{"name":"root"}}' > "$D/app.json"
printf "apply plugin: 'com.android.application'\nandroid {\n  buildTypes { release { } }\n}\n" > "$D/android/app/build.gradle"
printf '<manifest package="a.b"/>\n' > "$D/android/app/src/main/AndroidManifest.xml"
printf '{"expo":{"name":"two"}}' > "$D/apps/two/app.json"; printf '<plist/>' > "$D/apps/two/ios/App/Info.plist"
printf 'android { buildTypes { release { minifyEnabled true } } }\n' > "$D/.superpowers/b/build.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'ANDROID-R8-OPTIMIZATION-MISSING' <<< "$OUT" && ok "2431-58 with a nested app a cached Gradle file does not hide a missing R8 setting" || bad "2431-58 with a nested app a cached Gradle file does not hide a missing R8 setting"
rm -rf "$D"
# A consent word in a lockfile does not clear a real cookie write.
D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf 'document.cookie = "a=1";\n' > "$D/app.js"
printf '{"packages":{"node_modules/x":{"resolved":"https://r.example.com/acceptCookies/-/x.tgz"}}}\n' > "$D/package-lock.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && ok "2431-59 a consent word in a lockfile does not clear a real cookie write" || bad "2431-59 a consent word in a lockfile does not clear a real cookie write"
rm -rf "$D"
# Scanning src itself still skips every cache name inside it, only dist-dev is kept there.
for VD in grafana-data graphify-out .superpowers .next; do
  D="$(mktemp -d)"; mkdir -p "$D/src/$VD/deep"; printf '<html></html>' > "$D/src/index.html"
  printf 'document.cookie = "a=1";\n' > "$D/src/$VD/deep/plugin.js"
  OUT="$(cd "$D/src" && bash "$GUARD" . 2>&1)"
  grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && bad "2431-60 scanning src skips a $VD cache inside it" || ok "2431-60 scanning src skips a $VD cache inside it"
  rm -rf "$D"
done
# A symlink named like any cache is not followed as an app.
for VD in grafana-data graphify-out .next; do
  D="$(mktemp -d)"; X="$(mktemp -d)"; printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/package.json"
  mkdir -p "$D/ios/App.xcodeproj" "$X/ios/App.xcodeproj" "$X/android"; printf '{\n}\n' > "$D/ios/App.xcodeproj/project.pbxproj"; printf '{\n}\n' > "$X/ios/App.xcodeproj/project.pbxproj"
  printf '{"expo":{"name":"cached"}}\n' > "$X/app.json"; printf '{"dependencies":{"expo":"51.0.0","react-native":"0.74.0","react":"18.2.0"}}\n' > "$X/package.json"
  printf 'const API = "http://localhost:4873/api";\n' > "$X/App.tsx"; ln -s "$X" "$D/$VD"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -qE "APPLE-2.1-STAGING-BACKEND|/$VD" <<< "$OUT" && bad "2431-61 a symlinked $VD cache is not scanned" || ok "2431-61 a symlinked $VD cache is not scanned"
  rm -rf "$D" "$X"
done
# With twenty lockfiles of any kind, a finding still names the app file.
for LK in package-lock.json npm-shrinkwrap.json pnpm-lock.yaml; do
  D="$(mktemp -d)"; mkdir -p "$D/app/src/main" "$D/web"
  printf '<manifest/>' > "$D/app/src/main/AndroidManifest.xml"; printf 'android { defaultConfig { targetSdkVersion 35 } }\n' > "$D/app/build.gradle"
  for i in $(seq 1 20); do mkdir -p "$D/p$i"; printf 'funding: https://github.com/sponsors/y gtag\n' > "$D/p$i/$LK"; done
  printf 'val url = "https://github.com/sponsors/me"\n' > "$D/app/Donate.kt"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'file[.] app/Donate[.]kt' <<<"$(grep -A1 'GOOGLE-PAYMENTS-DONATION-LINK' <<<"$OUT")" && ok "2431-62 with twenty $LK files the donation finding names the app file" || bad "2431-62 with twenty $LK files the donation finding names the app file"
  rm -rf "$D"
  D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf 'gtag("config", "G-1");\n' > "$D/app.js"
  for i in $(seq 1 20); do mkdir -p "$D/p$i"; printf 'gtag\n' > "$D/p$i/$LK"; done
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'file[.] app[.]js' <<<"$(grep -A1 'WEB-TRACKING-TECHNOLOGIES' <<<"$OUT")" && ok "2431-63 with twenty $LK files the tracking finding names the app file" || bad "2431-63 with twenty $LK files the tracking finding names the app file"
  rm -rf "$D"
done
# Scanning src: a nested dist-dev output is skipped, a dist-dev directly under a nested src is read.
D="$(mktemp -d)"; mkdir -p "$D/src/tools/dist-dev" "$D/src/pkg/src/dist-dev"; printf '<html></html>' > "$D/src/index.html"
printf 'document.cookie = "a=1";\n' > "$D/src/tools/dist-dev/plugin.js"
OUT="$(cd "$D/src" && bash "$GUARD" . 2>&1)"
grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && bad "2431-64 scanning src skips a nested dist-dev output" || ok "2431-64 scanning src skips a nested dist-dev output"
printf 'document.cookie = "a=1";\n' > "$D/src/pkg/src/dist-dev/app.js"; rm "$D/src/tools/dist-dev/plugin.js"
OUT="$(cd "$D/src" && bash "$GUARD" . 2>&1)"
grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && ok "2431-65 scanning src reads a dist-dev directly under a nested src" || bad "2431-65 scanning src reads a dist-dev directly under a nested src"
rm -rf "$D"
# A file whose name only ends in a lockfile name is app source and is read.
for LK in my-package-lock.json my-npm-shrinkwrap.json my-pnpm-lock.yaml; do
  D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf 'document.cookie = "a=1";\n' > "$D/$LK"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && ok "2431-66 $LK is not a lockfile and is read" || bad "2431-66 $LK is not a lockfile and is read"
  rm -rf "$D"
done
# Each consent word in app source clears the cookie check.
for W in cookieBanner cookieConsentBanner acceptCookies cookiePreferences; do
  D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf 'document.cookie = "a=1";\n%s();\n' "$W" > "$D/app.js"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && bad "2431-67 $W in app source clears the cookie check" || ok "2431-67 $W in app source clears the cookie check"
  rm -rf "$D"
done
# A file whose name only starts with a lockfile name is app source and is read.
D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf 'document.cookie = "a=1";\n' > "$D/package-lock.json.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && ok "2431-68 package-lock.json.js is not a lockfile and is read" || bad "2431-68 package-lock.json.js is not a lockfile and is read"
rm -rf "$D"
# Each consent word in app source clears the tracking check.
for W in consentTracking disableTracking optOutTracking trackingPreferences; do
  D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf 'gtag("config", "G-1");\n%s();\n' "$W" > "$D/app.js"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'WEB-TRACKING-TECHNOLOGIES' <<< "$OUT" && bad "2431-69 $W in app source clears the tracking check" || ok "2431-69 $W in app source clears the tracking check"
  rm -rf "$D"
done
# Every donation host in app source fires on its own.
for U in opencollective.com/me ko-fi.com/me patreon.com/me buymeacoffee.com/me github.com/sponsors/me liberapay.com/me paypal.com/donate; do
  D="$(mktemp -d)"; mkdir -p "$D/app/src/main"; printf '<manifest/>' > "$D/app/src/main/AndroidManifest.xml"; printf 'android { defaultConfig { targetSdkVersion 35 } }\n' > "$D/app/build.gradle"
  printf 'val url = "https://%s"\n' "$U" > "$D/app/Donate.kt"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'file[.] app/Donate[.]kt' <<<"$(grep -A1 'GOOGLE-PAYMENTS-DONATION-LINK' <<<"$OUT")" && ok "2431-70 a $U link fires and names the file" || bad "2431-70 a $U link fires and names the file"
  rm -rf "$D"
done
# Every cookie API in app source fires on its own.
for C in 'document.cookie = "a=1";' 'setCookie("a", "1");' 'cookieStore.set("a", "1");' 'import Cookies from "js-cookie";' 'const cookieConsent = load();'; do
  D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf '%s\n' "$C" > "$D/app.js"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'file[.] app[.]js' <<<"$(grep -A1 'WEB-COOKIE-CONSENT' <<<"$OUT")" && ok "2431-71 a cookie write ($C) fires and names the file" || bad "2431-71 a cookie write ($C) fires and names the file"
  rm -rf "$D"
done
# Every tracker in app source fires on its own.
for K in 'gtag("config", "G-1");' 'fbq("init", "1");' 'load("https://www.google-analytics.com/a");' 'trackingPixel();' 'load("/analytics.js");' 'hotjar.init(1);'; do
  D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf '%s\n' "$K" > "$D/app.js"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'file[.] app[.]js' <<<"$(grep -A1 'WEB-TRACKING-TECHNOLOGIES' <<<"$OUT")" && ok "2431-72 a tracker ($K) fires and names the file" || bad "2431-72 a tracker ($K) fires and names the file"
  rm -rf "$D"
done
# A top-level dist-dev symlink under an ordinary root is output, not another app.
D="$(mktemp -d)"; X="$(mktemp -d)"; printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$D/package.json"
mkdir -p "$D/ios/App.xcodeproj" "$X/ios/App.xcodeproj" "$X/android"; printf '{\n}\n' > "$D/ios/App.xcodeproj/project.pbxproj"; printf '{\n}\n' > "$X/ios/App.xcodeproj/project.pbxproj"
printf '{"expo":{"name":"cached"}}\n' > "$X/app.json"; printf '{"dependencies":{"expo":"51.0.0","react-native":"0.74.0","react":"18.2.0"}}\n' > "$X/package.json"
printf 'const API = "http://localhost:4873/api";\n' > "$X/App.tsx"; ln -s "$X" "$D/dist-dev"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -qE 'APPLE-2.1-STAGING-BACKEND|dist-dev' <<< "$OUT" && bad "2431-73 a top-level dist-dev symlink is not scanned" || ok "2431-73 a top-level dist-dev symlink is not scanned"
rm -rf "$D" "$X"
# A nested iOS app does not make an Android-only root an iOS app.
D="$(mktemp -d)"; mkdir -p "$D/android/app/src/main" "$D/apps/child/ios/Child"
printf '{"expo":{"name":"root"}}' > "$D/app.json"
printf 'apply plugin: "com.android.application"\nandroid { buildTypes { release { minifyEnabled true } } }\n' > "$D/android/app/build.gradle"
printf '<manifest package="a.b"/>\n' > "$D/android/app/src/main/AndroidManifest.xml"
printf '{"expo":{"name":"child"}}' > "$D/apps/child/app.json"; printf '<plist><dict></dict></plist>' > "$D/apps/child/ios/Child/Info.plist"
OUT="$(bash "$GUARD" "$D" 2>&1)"
[ "$(grep -m1 '^Platforms[.]' <<< "$OUT")" = "Platforms. iOS=0 Android=1 Web=0" ] && ok "2431-74 a nested iOS app does not make the root an iOS app" || bad "2431-74 a nested iOS app does not make the root an iOS app"
rm -rf "$D"
# Under Expo Router a test-named route ships and is read, an app/ lockfile is not.
D="$(mktemp -d)"; mkdir -p "$D/ios/App" "$D/app"; printf '<plist/>' > "$D/ios/App/Info.plist"
printf '{"name":"t","dependencies":{"expo":"52.0.0","expo-router":"4.0.0","react-native":"0.76.0"}}\n' > "$D/package.json"
printf 'export default function Home() { return null }\n' > "$D/app/index.tsx"
printf '{"packages":{"x":{"resolved":"http://localhost:4873/x.tgz"}}}\n' > "$D/app/package-lock.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-2.1-STAGING-BACKEND' <<< "$OUT" && bad "2431-75 an app/ lockfile under Expo Router is not read" || ok "2431-75 an app/ lockfile under Expo Router is not read"
printf 'export default function T() { fetch("http://localhost:3000/x"); return null }\n' > "$D/app/debug.test.tsx"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'file[.] app/debug[.]test[.]tsx' <<<"$(grep -A1 'APPLE-2.1-STAGING-BACKEND' <<<"$OUT")" && ok "2431-76 a test-named Expo Router route is still read" || bad "2431-76 a test-named Expo Router route is still read"
rm -rf "$D"
# A name that only looks like document.cookie is not a cookie write, and a real one is critical.
D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf 'const document_cookie = 1;\n' > "$D/app.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && bad "2431-77 document_cookie is not a cookie write" || ok "2431-77 document_cookie is not a cookie write"
printf 'document.cookie = "a=1";\n' > "$D/app.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q '\[CRITICAL\] WEB-COOKIE-CONSENT' <<< "$OUT" && ok "2431-78 a cookie write without consent is critical" || bad "2431-78 a cookie write without consent is critical"
rm -rf "$D"
# An Objective-C RCTAppDelegate host stays in the root scan.
D="$(mktemp -d)"; mkdir -p "$D/ios/Main.xcodeproj" "$D/ios/Main" "$D/Native/Native.xcodeproj" "$D/Native/js"
printf '{"name":"r","dependencies":{"expo":"51.0.0","react-native":"0.74.0"}}' > "$D/package.json"
printf 'module.exports = { name: "r" };\n' > "$D/app.config.js"
printf 'productType = "com.apple.product-type.application";\n' > "$D/ios/Main.xcodeproj/project.pbxproj"
printf 'productType = "com.apple.product-type.application";\n' > "$D/Native/Native.xcodeproj/project.pbxproj"
printf '<plist><dict></dict></plist>' > "$D/ios/Main/Info.plist"; printf '<plist><dict></dict></plist>' > "$D/Native/Info.plist"
printf '#import <RCTAppDelegate.h>\n@interface AppDelegate : RCTAppDelegate\n@end\n' > "$D/Native/AppDelegate.mm"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q "^App[.] $D/Native\$" <<< "$OUT" && bad "2431-79 an Objective-C RCTAppDelegate host stays in the root scan" || ok "2431-79 an Objective-C RCTAppDelegate host stays in the root scan"
rm -rf "$D"
# An RN host whose only React marker sits in a header, a Gradle script, a Podfile or the project file stays with the root.
mk_rn_brownfield() {  # $1 dir
  mkdir -p "$1/ios/Main.xcodeproj" "$1/ios/Main" "$1/Native/Native.xcodeproj"
  printf '{"name":"r","dependencies":{"react-native":"0.76.0"}}\n' > "$1/package.json"; printf '{"name":"R","displayName":"R"}\n' > "$1/app.json"
  printf 'productType = "com.apple.product-type.application";\n' > "$1/ios/Main.xcodeproj/project.pbxproj"; printf '<plist><dict></dict></plist>' > "$1/ios/Main/Info.plist"
  printf 'productType = "com.apple.product-type.application";\n' > "$1/Native/Native.xcodeproj/project.pbxproj"; printf '<plist><dict></dict></plist>' > "$1/Native/Info.plist"
}
for K in h gradle podfile pbxproj; do
  D="$(mktemp -d)"; mk_rn_brownfield "$D"
  case "$K" in
    h) printf '#import <React/RCTBridge.h>\n' > "$D/Native/Bridge.h" ;;
    gradle) printf 'dependencies { implementation "com.facebook.react:react-native:+" }\n' > "$D/Native/extra.gradle" ;;
    podfile) printf "pod 'React-Core'\n" > "$D/Native/Podfile" ;;
    pbxproj) printf '/* React-Core */\n' >> "$D/Native/Native.xcodeproj/project.pbxproj" ;;
  esac
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q '^Apps[.] ' <<< "$OUT" && bad "2431-80 a React marker in a $K file keeps the host with the root" || ok "2431-80 a React marker in a $K file keeps the host with the root"
  rm -rf "$D"
done
# A Pods Info.plist does not give an Android app below the root an iOS side.
D="$(mktemp -d)"; mkdir -p "$D/android/app/src/main" "$D/Native/app/src/main" "$D/Native/app/Pods/X"
printf '{"name":"r","dependencies":{"react-native":"0.76.0"}}\n' > "$D/package.json"; printf '{"name":"R","displayName":"R"}\n' > "$D/app.json"
printf 'apply plugin: "com.android.application"\n' > "$D/android/app/build.gradle"; printf '<manifest package="a.b"/>\n' > "$D/android/app/src/main/AndroidManifest.xml"
printf 'apply plugin: "com.android.application"\n' > "$D/Native/app/build.gradle"; printf '<manifest package="c.d"/>\n' > "$D/Native/app/src/main/AndroidManifest.xml"
printf '<plist><dict></dict></plist>' > "$D/Native/app/Pods/X/Info.plist"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q '^Apps[.] 2 app roots' <<< "$OUT" && ok "2431-81 a Pods Info.plist does not keep an Android app with an Android-only root" || bad "2431-81 a Pods Info.plist does not keep an Android app with an Android-only root"
rm -rf "$D"
# A manifest under build does not give an iOS app below the root an Android side.
D="$(mktemp -d)"; mk_rn_brownfield "$D"; mkdir -p "$D/Native/build/gen"; printf '<manifest package="c.d"/>\n' > "$D/Native/build/gen/AndroidManifest.xml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q '^Apps[.] 2 app roots' <<< "$OUT" && ok "2431-82 a build manifest does not keep an iOS app with an iOS-only root" || bad "2431-82 a build manifest does not keep an iOS app with an iOS-only root"
rm -rf "$D"
# A link inside src/dist-dev is a real app, since src/dist-dev is source.
P="$(mktemp -d)"; R="$P/R"; X="$(mktemp -d)"; mkdir -p "$R/web/src/dist-dev" "$X/App.xcodeproj" "$X/App"
printf 'export const ok = 1;\n' > "$R/web/src/index.ts"
printf 'productType = "com.apple.product-type.application";\n' > "$X/App.xcodeproj/project.pbxproj"; printf '<plist><dict></dict></plist>' > "$X/App/Info.plist"
ln -s "$X" "$R/web/src/dist-dev/mobile"
OUT="$(bash "$GUARD" "$R" 2>&1)"
grep -q '^Apps[.] 2 app roots' <<< "$OUT" && ok "2431-83 a linked app inside src/dist-dev is scanned on its own" || bad "2431-83 a linked app inside src/dist-dev is scanned on its own"
rm -rf "$P" "$X"
# A lockfile stays out even where Expo Router keeps every file, in a project folder named app.
P="$(mktemp -d)"; D="$P/app"; mkdir -p "$D/app" "$D/ios/App"; printf '<plist/>' > "$D/ios/App/Info.plist"
printf '{"name":"t","dependencies":{"expo":"52.0.0","expo-router":"4.0.0","react-native":"0.76.0"}}\n' > "$D/package.json"
printf '{"expo":{"name":"a"}}\n' > "$D/app.json"; printf 'export default function Home() { return null }\n' > "$D/app/index.tsx"
printf '{"packages":{"node_modules/a":{"funding":{"url":"https://example.com/fund"}}}}\n' > "$D/package-lock.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'BOTH-PLACEHOLDER' <<< "$OUT" && bad "2431-84 a lockfile stays out of an Expo Router project named app" || ok "2431-84 a lockfile stays out of an Expo Router project named app"
rm -rf "$P"
# A cache name in the scan root's own path does not hide a linked app below it.
P="$(mktemp -d)"; D="$P/.next/workspace"; X="$(mktemp -d)"; mkdir -p "$D/apps/web" "$X/ios/App.xcodeproj"
printf '{"name":"root","workspaces":["apps/*"]}\n' > "$D/package.json"; printf '<html></html>\n' > "$D/apps/web/index.html"; printf '{"name":"web"}\n' > "$D/apps/web/package.json"
printf '{\n}\n' > "$X/ios/App.xcodeproj/project.pbxproj"; printf '{"dependencies":{"react-native":"0.74.0","react":"18.2.0"}}\n' > "$X/package.json"
printf 'export const ok = 1;\n' > "$X/App.tsx"; printf "platform :ios, '9.0'\n" > "$X/ios/Podfile"
ln -s "$X" "$D/apps/mobile"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'APPLE-MIN-DEPLOYMENT-TARGET-IOS13' <<< "$OUT" && ok "2431-85 a cache name above the scan root does not hide a linked app" || bad "2431-85 a cache name above the scan root does not hide a linked app"
rm -rf "$P" "$X"
# Glob characters in the scan root's path never let a nested cache in.
for N in 'project[1]' 'project]1' 'project*' 'project?' 'project\x'; do
  P="$(mktemp -d)"; D="$P/$N/.next"; mkdir -p "$D/tools/.next"; printf '<html></html>' > "$D/index.html"
  printf 'document.cookie = "a=1";\n' > "$D/tools/.next/plugin.js"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && bad "2431-86 a nested cache stays out when the root path holds $N" || ok "2431-86 a nested cache stays out when the root path holds $N"
  mkdir -p "$D/android/app/src/main"; printf '<manifest package="a.b"/>' > "$D/android/app/src/main/AndroidManifest.xml"
  printf 'apply plugin: "com.android.application"\nandroid { buildTypes { release { minifyEnabled true } } }\n' > "$D/android/app/build.gradle"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'ANDROID-R8-OPTIMIZATION-MISSING' <<< "$OUT" && bad "2431-89 the root's own Gradle file is read when its path holds $N" || ok "2431-89 the root's own Gradle file is read when its path holds $N"
  rm -rf "$P"
done
# A name with an underscore where a dot belongs is not a donation link or a tracker.
for U in opencollective_com ko-fi_com patreon_com buymeacoffee_com github_com/sponsors liberapay_com paypal_com/donate; do
  D="$(mktemp -d)"; mkdir -p "$D/app/src/main"; printf '<manifest/>' > "$D/app/src/main/AndroidManifest.xml"; printf 'android { defaultConfig { targetSdkVersion 35 } }\n' > "$D/app/build.gradle"
  printf 'val k = "%s"\n' "$U" > "$D/app/Donate.kt"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'GOOGLE-PAYMENTS-DONATION-LINK' <<< "$OUT" && bad "2431-87 $U is not a donation link" || ok "2431-87 $U is not a donation link"
  rm -rf "$D"
done
D="$(mktemp -d)"; printf '<html></html>' > "$D/index.html"; printf 'const analytics_js = 1;\n' > "$D/app.js"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'WEB-TRACKING-TECHNOLOGIES' <<< "$OUT" && bad "2431-88 analytics_js is not a tracker" || ok "2431-88 analytics_js is not a tracker"
rm -rf "$D"
# Every file type the embedded-host probe reads can carry the React marker on its own.
for K in swift m mm kt java kts; do
  D="$(mktemp -d)"; mk_rn_brownfield "$D"
  case "$K" in
    swift) printf 'import React_RCTAppDelegate\nclass AppDelegate: RCTAppDelegate {}\n' > "$D/Native/Host.swift" ;;
    m) printf '#import <React/RCTRootView.h>\n' > "$D/Native/Host.m" ;;
    mm) printf '#import <React/RCTRootView.h>\n' > "$D/Native/Host.mm" ;;
    kt) printf 'class MainActivity : ReactActivity()\n' > "$D/Native/MainActivity.kt" ;;
    java) printf 'public class MainActivity extends ReactActivity {}\n' > "$D/Native/MainActivity.java" ;;
    kts) printf 'dependencies { implementation("com.facebook.react:react-native:+") }\n' > "$D/Native/extra.gradle.kts" ;;
  esac
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q '^Apps[.] ' <<< "$OUT" && bad "2431-90 a React marker in a $K file keeps the host with the root" || ok "2431-90 a React marker in a $K file keeps the host with the root"
  rm -rf "$D"
done
# Only a dist-dev directly under a src folder is source.
for F in src/tools/dist-dev mysrc/dist-dev; do
  D="$(mktemp -d)"; mkdir -p "$D/$F"; printf '<html></html>' > "$D/index.html"; printf 'document.cookie = "a=1";\n' > "$D/$F/plugin.js"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && bad "2431-91 $F is output, not source" || ok "2431-91 $F is output, not source"
  rm -rf "$D"
done
D="$(mktemp -d)"; mkdir -p "$D/src/dist-dev/tools/dist-dev"; printf '<html></html>' > "$D/src/index.html"; printf 'document.cookie = "a=1";\n' > "$D/src/dist-dev/tools/dist-dev/plugin.js"
OUT="$(cd "$D/src" && bash "$GUARD" . 2>&1)"
grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && bad "2431-92 scanning src skips a dist-dev nested in its dist-dev" || ok "2431-92 scanning src skips a dist-dev nested in its dist-dev"
rm -rf "$D"
# Each React, Expo, Flutter, Capacitor or Cordova marker alone keeps a native host with the root.
while IFS= read -r MK; do
  [ -n "$MK" ] || continue
  D="$(mktemp -d)"; mk_rn_brownfield "$D"; printf '%s\n' "$MK" > "$D/Native/Host.swift"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q '^Apps[.] ' <<< "$OUT" && bad "2431-93 the marker ($MK) keeps the host with the root" || ok "2431-93 the marker ($MK) keeps the host with the root"
  rm -rf "$D"
done <<'MARKERS'
let b: RCTBridge?
let v: RCTRootView?
let v: RCTSurfaceHostingProxyRootView?
let v: RCTSurfaceHostingView?
let f: RCTReactNativeFactory?
class A: RCTAppDelegate {}
import React
import React_Core
class M: ReactActivity {}
class H: ReactNativeHost {}
class A: ReactApplication {}
let m: ReactInstanceManager?
class D: RCTDefaultReactNativeFactoryDelegate {}
class D: ReactNativeDelegate {}
class A: ExpoAppDelegate {}
let f: ExpoReactNativeFactory?
pod 'React-Core'
// react-native host
let c = CodePush.self
import ExpoModulesCore
class A: EXAppDelegate {}
let e: FlutterEngine?
let v: FlutterViewController?
#import <Flutter/Flutter.h>
#import <React/Foo.h>
import Capacitor
#import <Capacitor/Capacitor.h>
let v: CAPBridgeViewController?
#import <Cordova/Foo.h>
import Cordova
let v: CDVViewController?
let p: CDVPlugin?
class A: CDVAppDelegate {}
import Flutter
MARKERS
# A symlink into src keeps src/dist-dev as source when the scan starts at the link.
P="$(mktemp -d)"; mkdir -p "$P/src/dist-dev"; printf '<html></html>' > "$P/src/index.html"; printf 'document.cookie = "a=1";\n' > "$P/src/dist-dev/app.js"
ln -s "$P/src" "$P/mobile"
OUT="$(cd "$P/mobile" && bash "$GUARD" . 2>&1)"
grep -q 'WEB-COOKIE-CONSENT' <<< "$OUT" && ok "2431-94 src/dist-dev reached through a symlink is still source" || bad "2431-94 src/dist-dev reached through a symlink is still source"
rm -rf "$P"
# A marker is still found when the host has enough native files that grep runs in several batches.
D="$(mktemp -d)"; mk_rn_brownfield "$D"; printf 'import React\n' > "$D/Native/Host.swift"
LONG="$(printf 'a%.0s' $(seq 1 240))"; L="$D/Native/vendor/$LONG/$LONG/$LONG"; mkdir -p "$L"; i=0
while [ "$i" -lt 1500 ]; do : > "$L/$i.mm"; i=$((i+1)); done
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q '^Apps[.] ' <<< "$OUT" && bad "2431-95 a marker is found across several grep batches" || ok "2431-95 a marker is found across several grep batches"
rm -rf "$D"
# A native source file that is a symlink out of the project is not read, so its marker does not pool the host.
D="$(mktemp -d)"; X="$(mktemp -d)"; mk_rn_brownfield "$D"; printf 'import React\n' > "$X/Host.swift"; ln -s "$X/Host.swift" "$D/Native/Host.swift"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q '^Apps[.] ' <<< "$OUT" && ok "2431-96 a symlinked native file outside the project is not read" || bad "2431-96 a symlinked native file outside the project is not read"
rm -rf "$D" "$X"
# Near misses of the anchored and dotted host markers do not pool an independent native app.
for MK in 'import ReactiveSwift' '#import <Flutter/FlutterXh>' '#import <Capacitor/CapacitorXh>'; do
  D="$(mktemp -d)"; mk_rn_brownfield "$D"; printf '%s\n' "$MK" > "$D/Native/Host.swift"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q '^Apps[.] ' <<< "$OUT" && ok "2431-97 a near miss ($MK) keeps the native app apart" || bad "2431-97 a near miss ($MK) keeps the native app apart"
  rm -rf "$D"
done
# A marker inside a pruned folder (vendored packages, build output, caches) does not pool the native app.
for PD in Pods node_modules build grafana-data graphify-out .superpowers .next dist-dev; do
  D="$(mktemp -d)"; mk_rn_brownfield "$D"; mkdir -p "$D/Native/$PD/pkg"; printf 'import React\n' > "$D/Native/$PD/pkg/Host.swift"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q '^Apps[.] ' <<< "$OUT" && ok "2431-98 a marker under $PD keeps the native app apart" || bad "2431-98 a marker under $PD keeps the native app apart"
  rm -rf "$D"
done
# A plist, an Xcode project or an app build.gradle that sits only in a pruned folder does not make a native app.
for PD in Pods node_modules build; do
  D="$(mktemp -d)"; mk_rn_brownfield "$D"; mkdir -p "$D/Native/$PD/x"; mv "$D/Native/Info.plist" "$D/Native/$PD/x/Info.plist"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q '^Apps[.] ' <<< "$OUT" && bad "2431-99 an Info.plist only under $PD is not a native app" || ok "2431-99 an Info.plist only under $PD is not a native app"
  rm -rf "$D"
  D="$(mktemp -d)"; mk_rn_brownfield "$D"; mkdir -p "$D/Native/$PD"; mv "$D/Native/Native.xcodeproj" "$D/Native/$PD/Native.xcodeproj"; mkdir -p "$D/Native/Native.xcworkspace"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q '^Apps[.] ' <<< "$OUT" && bad "2431-99 an Xcode app project only under $PD is not a native app" || ok "2431-99 an Xcode app project only under $PD is not a native app"
  rm -rf "$D"
done
for PD in node_modules build; do
  D="$(mktemp -d)"; mkdir -p "$D/android/app/src/main" "$D/Native/app/src/main" "$D/Native/$PD/app"; printf "include ':app'\n" > "$D/Native/settings.gradle"
  printf '{"name":"r","dependencies":{"react-native":"0.76.0"}}\n' > "$D/package.json"; printf '{"name":"R","displayName":"R"}\n' > "$D/app.json"
  printf 'apply plugin: "com.android.application"\n' > "$D/android/app/build.gradle"; printf '<manifest package="a.b"/>\n' > "$D/android/app/src/main/AndroidManifest.xml"
  printf 'apply plugin: "com.android.application"\n' > "$D/Native/$PD/app/build.gradle"; printf '<manifest package="c.d"/>\n' > "$D/Native/app/src/main/AndroidManifest.xml"
  OUT="$(bash "$GUARD" "$D" 2>&1)"
  grep -q '^Apps[.] ' <<< "$OUT" && bad "2431-99 an app build.gradle only under $PD is not a native app" || ok "2431-99 an app build.gradle only under $PD is not a native app"
  rm -rf "$D"
done
# A file name holding a newline cannot make the host probe read a file outside the project.
D="$(mktemp -d)"; X="$(mktemp -d)"; mk_rn_brownfield "$D"; printf 'import React\n' > "$X/m.swift"
NL=$'\n'; mkdir -p "$D/Native/e$NL$X"; : > "$D/Native/e$NL$X/m.swift${NL}t.mm"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q '^Apps[.] ' <<< "$OUT" && ok "2431-100 a newline in a file name does not read outside the project" || bad "2431-100 a newline in a file name does not read outside the project"
rm -rf "$D" "$X"
# GOOGLE-ADAPTIVE-TIER3-ORIENTATION-LOCK reads only a merged release manifest (#2415).
T3_NS='xmlns:android="http://schemas.android.com/apk/res/android"'
T3_LAUNCH='<intent-filter><action android:name="android.intent.action.MAIN"/><category android:name="android.intent.category.LAUNCHER"/></intent-filter>'
# $1 dir, $2 merged path below app/build/intermediates or "", $3 targetSdk, $4 application attrs, $5 application body
mk_tier3() {
  mkdir -p "$1/app/src/main"
  printf 'apply plugin: "com.android.application"\nandroid { defaultConfig { targetSdkVersion %s } }\n' "$3" > "$1/app/build.gradle"
  printf '<manifest %s package="a.b"><application><activity android:name=".Main" android:screenOrientation="portrait">%s</activity></application></manifest>\n' "$T3_NS" "$T3_LAUNCH" > "$1/app/src/main/AndroidManifest.xml"
  if [ -n "$2" ]; then
    mkdir -p "$1/app/build/intermediates/$2"
    printf '<manifest %s package="a.b"><uses-sdk android:minSdkVersion="24" android:targetSdkVersion="%s"/><application %s>%s</application></manifest>\n' "$T3_NS" "$3" "$4" "$5" > "$1/app/build/intermediates/$2/AndroidManifest.xml"
  fi
}
t3_case() {  # $1 fire or silent, $2 label, then the mk_tier3 arguments after the dir
  local want="$1" label="$2" d; shift 2; d="$(mktemp -d)"; mk_tier3 "$d" "$@"
  OUT="$(bash "$GUARD" "$d" 2>&1)"
  if grep -Eq '^Note[.] GOOGLE-ADAPTIVE-TIER3-ORIENTATION-LOCK ' <<< "$OUT"; then
    if [ "$want" = fire ]; then ok "2415 $label"; else bad "2415 $label"; fi
  else
    if [ "$want" = silent ]; then ok "2415 $label"; else bad "2415 $label"; fi
  fi
  rm -rf "$d"
}
T3_ACT_PORT="<activity android:name=\".Main\" android:screenOrientation=\"portrait\">$T3_LAUNCH</activity>"
T3_ACT_NORES="<activity android:name=\".Main\" android:resizeableActivity=\"false\">$T3_LAUNCH</activity>"
T3_ACT_FREE="<activity android:name=\".Main\">$T3_LAUNCH</activity>"
T3_OPT='<property android:name="android.window.PROPERTY_COMPAT_ALLOW_RESTRICTED_RESIZABILITY" android:value="true"/>'
t3_case fire   "SDK 35 launcher with a portrait lock is reported" merged_manifests/release 35 "" "$T3_ACT_PORT"
t3_case fire   "SDK 35 launcher with resizeableActivity false is reported" merged_manifests/release 35 "" "$T3_ACT_NORES"
t3_case fire   "SDK 35 application resizeableActivity false is reported" merged_manifests/release 35 'android:resizeableActivity="false"' "$T3_ACT_FREE"
t3_case fire   "the newer merged_manifest variant task path is read" merged_manifest/release/processReleaseMainManifest 35 "" "$T3_ACT_PORT"
t3_case fire   "a flavor release variant is read" merged_manifests/prodRelease 35 "" "$T3_ACT_PORT"
t3_case fire   "SDK 36 lock with the activity opt-out property is reported" merged_manifests/release 36 "" "<activity android:name=\".Main\" android:screenOrientation=\"portrait\">$T3_OPT$T3_LAUNCH</activity>"
t3_case fire   "SDK 36 lock with the application opt-out property is reported" merged_manifests/release 36 "" "$T3_OPT$T3_ACT_PORT"
t3_case silent "SDK 36 lock without the opt-out property stays silent" merged_manifests/release 36 "" "$T3_ACT_PORT"
t3_case silent "SDK 36 opt-out set to false stays silent" merged_manifests/release 36 "" "<activity android:name=\".Main\" android:screenOrientation=\"portrait\"><property android:name=\"android.window.PROPERTY_COMPAT_ALLOW_RESTRICTED_RESIZABILITY\" android:value=\"false\"/>$T3_LAUNCH</activity>"
t3_case silent "SDK 37 lock with the opt-out property stays silent" merged_manifests/release 37 "" "$T3_OPT$T3_ACT_PORT"
t3_case silent "a sources-only project reports nothing" "" 35 "" ""
t3_case silent "a debug-only merged manifest reports nothing" merged_manifests/debug 35 "" "$T3_ACT_PORT"
t3_case silent "a merged orientation that frees the lock stays silent" merged_manifests/release 35 "" "<activity android:name=\".Main\" android:screenOrientation=\"fullSensor\">$T3_LAUNCH</activity>"
t3_case silent "a merged launcher replaced to disabled stays silent" merged_manifests/release 35 "" "<activity android:name=\".Main\" android:enabled=\"false\" android:screenOrientation=\"portrait\">$T3_LAUNCH</activity>"
t3_case silent "a library supportsPictureInPicture true frees resizeableActivity false" merged_manifests/release 35 "" "<activity android:name=\".Main\" android:resizeableActivity=\"false\" android:supportsPictureInPicture=\"true\">$T3_LAUNCH</activity>"
t3_case silent "an application resizeableActivity resource abstains" merged_manifests/release 35 'android:resizeableActivity="@bool/can_resize"' "$T3_ACT_FREE"
t3_case silent "a screenOrientation placeholder abstains" merged_manifests/release 35 "" "<activity android:name=\".Main\" android:screenOrientation=\"\${orientation}\">$T3_LAUNCH</activity>"
t3_case silent "a screenOrientation theme reference abstains" merged_manifests/release 35 "" "<activity android:name=\".Main\" android:screenOrientation=\"?attr/orient\">$T3_LAUNCH</activity>"
t3_case silent "an enabled resource on a locked launcher abstains" merged_manifests/release 35 "" "<activity android:name=\".Main\" android:enabled=\"@bool/on\" android:screenOrientation=\"portrait\">$T3_LAUNCH</activity>"
t3_case silent "a supportsPictureInPicture resource abstains" merged_manifests/release 35 "" "<activity android:name=\".Main\" android:resizeableActivity=\"false\" android:supportsPictureInPicture=\"@bool/pip\">$T3_LAUNCH</activity>"
t3_case silent "an SDK 36 opt-out value placeholder abstains" merged_manifests/release 36 "" "<activity android:name=\".Main\" android:screenOrientation=\"portrait\"><property android:name=\"android.window.PROPERTY_COMPAT_ALLOW_RESTRICTED_RESIZABILITY\" android:value=\"\${optout}\"/>$T3_LAUNCH</activity>"
t3_case fire   "SDK 36 application opt-out true wins over an activity false" merged_manifests/release 36 "" "$T3_OPT<activity android:name=\".Main\" android:screenOrientation=\"portrait\"><property android:name=\"android.window.PROPERTY_COMPAT_ALLOW_RESTRICTED_RESIZABILITY\" android:value=\"false\"/>$T3_LAUNCH</activity>"
t3_case silent "a placeholder orientation with resizeableActivity false abstains" merged_manifests/release 35 "" "<activity android:name=\".Main\" android:screenOrientation=\"\${orientation}\" android:resizeableActivity=\"false\">$T3_LAUNCH</activity>"
t3_case silent "a theme orientation with resizeableActivity false abstains" merged_manifests/release 35 "" "<activity android:name=\".Main\" android:screenOrientation=\"?attr/orient\" android:resizeableActivity=\"false\">$T3_LAUNCH</activity>"
t3_case silent "supportsPictureInPicture True frees resizeableActivity false" merged_manifests/release 35 "" "<activity android:name=\".Main\" android:resizeableActivity=\"false\" android:supportsPictureInPicture=\"True\">$T3_LAUNCH</activity>"
t3_case silent "enabled False on a locked launcher stays silent" merged_manifests/release 35 "" "<activity android:name=\".Main\" android:enabled=\"False\" android:screenOrientation=\"portrait\">$T3_LAUNCH</activity>"
t3_case fire   "resizeableActivity FALSE with whitespace is reported" merged_manifests/release 35 "" "<activity android:name=\".Main\" android:resizeableActivity=\" FALSE \">$T3_LAUNCH</activity>"
t3_case silent "a supportsPictureInPicture resource with whitespace abstains" merged_manifests/release 35 "" "<activity android:name=\".Main\" android:resizeableActivity=\"false\" android:supportsPictureInPicture=\" @bool/pip \">$T3_LAUNCH</activity>"
t3_case silent "an application opt-out resource with whitespace abstains at SDK 36" merged_manifests/release 36 "" "<property android:name=\"android.window.PROPERTY_COMPAT_ALLOW_RESTRICTED_RESIZABILITY\" android:value=\" @bool/optout \"/><activity android:name=\".Main\" android:screenOrientation=\"portrait\">$T3_OPT$T3_LAUNCH</activity>"
t3_case silent "an application opt-out resource with an activity opt-out true abstains" merged_manifests/release 36 "" "<property android:name=\"android.window.PROPERTY_COMPAT_ALLOW_RESTRICTED_RESIZABILITY\" android:value=\"@bool/optout\"/><activity android:name=\".Main\" android:screenOrientation=\"portrait\">$T3_OPT$T3_LAUNCH</activity>"
t3_case silent "an application opt-out placeholder with an activity opt-out true abstains" merged_manifests/release 36 "" "<property android:name=\"android.window.PROPERTY_COMPAT_ALLOW_RESTRICTED_RESIZABILITY\" android:value=\"\${optout}\"/><activity android:name=\".Main\" android:screenOrientation=\"portrait\">$T3_OPT$T3_LAUNCH</activity>"
t3_case silent "an application opt-out theme reference with an activity opt-out true abstains" merged_manifests/release 36 "" "<property android:name=\"android.window.PROPERTY_COMPAT_ALLOW_RESTRICTED_RESIZABILITY\" android:value=\"?attr/optout\"/><activity android:name=\".Main\" android:screenOrientation=\"portrait\">$T3_OPT$T3_LAUNCH</activity>"
t3_case silent "a launcher alias retargeted to a resizable activity stays silent" merged_manifests/release 35 "" "<activity android:name=\".Locked\" android:screenOrientation=\"portrait\"/><activity android:name=\".Free\"/><activity-alias android:name=\".Start\" android:targetActivity=\".Free\">$T3_LAUNCH</activity-alias>"
t3_case silent "a locked activity that is not a launcher stays silent" merged_manifests/release 35 "" "$T3_ACT_FREE<activity android:name=\".Player\" android:screenOrientation=\"landscape\"/>"
t3_case silent "a game is left to the separate games bar" merged_manifests/release 35 'android:appCategory="game"' "$T3_ACT_PORT"
# A library merged manifest keeps its own target SDK, so only application modules are judged.
D="$(mktemp -d)"; mk_tier3 "$D" merged_manifests/release 35 "" "$T3_ACT_FREE"
mkdir -p "$D/library/build/intermediates/merged_manifest/release/processReleaseManifest"
printf 'plugins { id "com.android.library" }\nandroid { defaultConfig { targetSdkVersion 35 } }\n' > "$D/library/build.gradle"
printf '<manifest %s package="c.d"><uses-sdk android:targetSdkVersion="35"/><application>%s</application></manifest>\n' "$T3_NS" "$T3_ACT_PORT" > "$D/library/build/intermediates/merged_manifest/release/processReleaseManifest/AndroidManifest.xml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^Note[.] GOOGLE-ADAPTIVE-TIER3-ORIENTATION-LOCK ' <<< "$OUT" && bad "2415 a locked library beside a free app stays silent" || ok "2415 a locked library beside a free app stays silent"
printf '<manifest %s package="a.b"><uses-sdk android:targetSdkVersion="35"/><application>%s</application></manifest>\n' "$T3_NS" "$T3_ACT_PORT" > "$D/app/build/intermediates/merged_manifests/release/AndroidManifest.xml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^Note[.] GOOGLE-ADAPTIVE-TIER3-ORIENTATION-LOCK ' <<< "$OUT" && ok "2415 a locked app beside a library is reported" || bad "2415 a locked app beside a library is reported"
rm -rf "$D"
# The orientation lock stays a manual check, so a lock prints a note and never a finding.
D="$(mktemp -d)"; mk_tier3 "$D" merged_manifests/release 35 "" "$T3_ACT_PORT"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^  \[(CRITICAL|HIGH|MEDIUM)\] +GOOGLE-ADAPTIVE-TIER3-ORIENTATION-LOCK' <<< "$OUT" && bad "2415 the orientation lock never raises a finding" || ok "2415 the orientation lock never raises a finding"
rm -rf "$D"
# A module whose manifest sits outside src/ is still judged by its merged value.
D="$(mktemp -d)"; mk_tier3 "$D" merged_manifests/release 35 "" "$T3_ACT_FREE"
mkdir -p "$D/app/manifest"; mv "$D/app/src/main/AndroidManifest.xml" "$D/app/manifest/AndroidManifest.xml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^Note[.] GOOGLE-ADAPTIVE-TIER3-ORIENTATION-LOCK ' <<< "$OUT" && bad "2415 a module manifest outside src freed in the merged manifest stays silent" || ok "2415 a module manifest outside src freed in the merged manifest stays silent"
rm -rf "$D"
D="$(mktemp -d)"; mk_tier3 "$D" merged_manifests/release 35 "" "$T3_ACT_PORT"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -q 'manifest at app/build/intermediates/merged_manifests/release/AndroidManifest[.]xml:1' <<< "$OUT" && ok "2415 the finding names the merged manifest" || bad "2415 the finding names the merged manifest"
rm -rf "$D"
# A module that cannot be classified with certainty as an application is skipped (#2415).
t3_gradle() {  # $1 fire or silent, $2 label, $3 app build.gradle body, $4 optional libs.versions.toml body
  local want="$1" label="$2" d; d="$(mktemp -d)"
  mk_tier3 "$d" merged_manifests/release 35 "" "$T3_ACT_PORT"
  printf '%s\n' "$3" > "$d/app/build.gradle"
  printf 'include(":app")\n' > "$d/settings.gradle"
  if [ -n "${4:-}" ]; then mkdir -p "$d/gradle"; printf '%s\n' "$4" > "$d/gradle/libs.versions.toml"; fi
  OUT="$(bash "$GUARD" "$d" 2>&1)"
  if grep -Eq '^Note[.] GOOGLE-ADAPTIVE-TIER3-ORIENTATION-LOCK ' <<< "$OUT"; then
    if [ "$want" = fire ]; then ok "2415 $label"; else bad "2415 $label"; fi
  else
    if [ "$want" = silent ]; then ok "2415 $label"; else bad "2415 $label"; fi
  fi
  rm -rf "$d"
}
T3_CAT_HEAD='[versions]
agp = "8.5.0"

[plugins]'
t3_gradle fire   "a commented former library plugin does not hide an app" '// Previously com.android.library
apply plugin: "com.android.application"'
t3_gradle silent "a commented former application plugin does not make a library report" '// was com.android.application
plugins { id "myorg.android.lib" }'
t3_gradle silent "a block-commented application plugin does not count" '/* id "com.android.application" */
plugins { id "myorg.android.lib" }'
t3_gradle silent "an application plugin marked apply false does not count" 'plugins { id("com.android.application") version "8.5.0" apply false }'
t3_gradle fire   "alias androidApplication resolves to the app plugin" 'plugins { alias(libs.plugins.androidApplication) }' "$T3_CAT_HEAD
androidApplication = { id = \"com.android.application\", version.ref = \"agp\" }"
t3_gradle fire   "alias android.application resolves through a dashed catalog key" 'plugins { alias(libs.plugins.android.application) }' "$T3_CAT_HEAD
android-application = \"com.android.application:8.5.0\""
t3_gradle fire   "a custom-named alias resolves to the app plugin" 'plugins { alias(libs.plugins.appPlugin) }' "$T3_CAT_HEAD
appPlugin = { id = \"com.android.application\", version = \"8.5.0\" }"
t3_gradle silent "a library alias is skipped" 'plugins { alias(libs.plugins.android.library) }' "$T3_CAT_HEAD
android-library = { id = \"com.android.library\", version.ref = \"agp\" }"
t3_gradle silent "an alias with no catalog is skipped" 'plugins { alias(libs.plugins.android.application) }'
t3_gradle silent "an alias missing from the catalog is skipped" 'plugins { alias(libs.plugins.android.application) }' "$T3_CAT_HEAD
kotlin-android = { id = \"org.jetbrains.kotlin.android\", version = \"2.0.0\" }"
t3_gradle fire   "a line-commented library plugin id does not hide an app" '// id "com.android.library"
apply plugin: "com.android.application"'
t3_gradle silent "a line-commented application plugin does not make a library report" '// apply plugin: "com.android.application"
plugins { id "myorg.android.lib" }'
t3_gradle silent "an unresolved alias beside the app plugin leaves the module unclassified" 'apply plugin: "com.android.application"
apply plugin: "kotlin-android"
plugins { alias(libs.plugins.convention.feature) }'
t3_gradle silent "an application plugin with apply false on the next line is uncertain" 'plugins {
    id("com.android.application")
        .apply(false)
}'
t3_gradle silent "an application plugin inside a nested block comment does not count" '/* outer /* inner */ id("com.android.application") */
plugins { id("myorg.android.lib") }'
t3_gradle silent "an application plugin inside a string after the plugins block does not count" 'plugins { id("myorg.android.lib") }
val example = """id("com.android.application")"""'
t3_gradle silent "a string expression inside the plugins block is uncertain" 'plugins { id("com.android." + "application") }'
t3_gradle fire   "a multiline Kotlin plugins block with the app plugin is reported" 'plugins {
    id("com.android.application")
    kotlin("android")
}'
t3_gradle fire   "a Groovy plugins block with the app plugin is reported" "plugins {
    id 'com.android.application'
    id 'org.jetbrains.kotlin.android'
}"
t3_gradle fire   "a nested block comment inside the plugins block is removed whole" 'plugins {
    id("com.android.application")
    /* was /* old */ id("com.android.library") */
}'
t3_gradle silent "an unterminated block comment is uncertain" 'plugins { id("com.android.application") }
/* open /* inner */'
t3_gradle silent "an apply plugin line inside a Groovy slashy string does not count" 'plugins { id "myorg.android.lib" }
def s = /
apply plugin: "com.android.application"
/'
t3_gradle silent "an apply plugin line inside a Groovy dollar-slashy string does not count" 'plugins { id "myorg.android.lib" }
def s = $/
apply plugin: "com.android.application"
/$'
# Kotlin has no slashy strings, so a division in build.gradle.kts stays classified.
D="$(mktemp -d)"; mk_tier3 "$D" merged_manifests/release 35 "" "$T3_ACT_PORT"
rm -f "$D/app/build.gradle"; printf 'plugins { id("com.android.application") }\nval half = 4 / 2\n' > "$D/app/build.gradle.kts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^Note[.] GOOGLE-ADAPTIVE-TIER3-ORIENTATION-LOCK ' <<< "$OUT" && ok "2415 a division in build.gradle.kts keeps the app classified" || bad "2415 a division in build.gradle.kts keeps the app classified"
rm -rf "$D"
t3_gradle silent "a dollar-slashy string opened with a slash pair stays uncertain" 'plugins { id "com.android.dynamic-feature" }
def example = $//
apply plugin: "com.android.application"
// /$'
t3_gradle silent "an apply plugin argument that is a variable is uncertain" 'def example = "com.android.application"
def S0 = "com.android.library"
apply plugin: S0'
t3_gradle silent "a backslash in a triple-quoted string is uncertain" 'apply plugin: "com.android.application"
def note = """a\"""
apply plugin: "com.android.library"
"""'
t3_gradle silent "a unicode escape outside strings is uncertain" 'plugins { id "myorg.android.lib" }
def x = \u0022
apply plugin: "com.android.application"
\u0022'
t3_gradle silent "another Android plugin beside the app plugin is uncertain" 'plugins {
    id "com.android.application"
    id "com.android.dynamic-feature"
}'
t3_gradle silent "two catalog keys naming one alias with different ids are uncertain" 'plugins { alias(libs.plugins.android.application) }' "$T3_CAT_HEAD
android-application = { id = \"com.android.library\", version.ref = \"agp\" }
android_application = { id = \"com.android.application\", version.ref = \"agp\" }"
# An apply call the reader does not recognise, here the Kotlin typed form, leaves the module uncertain.
D="$(mktemp -d)"; mk_tier3 "$D" merged_manifests/release 35 "" "$T3_ACT_PORT"
rm -f "$D/app/build.gradle"; printf 'plugins { id("com.android.application") }\napply<LibraryPlugin>()\n' > "$D/app/build.gradle.kts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^Note[.] GOOGLE-ADAPTIVE-TIER3-ORIENTATION-LOCK ' <<< "$OUT" && bad "2415 an unrecognised apply call beside the app plugin is uncertain" || ok "2415 an unrecognised apply call beside the app plugin is uncertain"
rm -rf "$D"
# The default catalog is read only at the settings root, and only when settings does not redefine catalogs.
D="$(mktemp -d)"; mk_tier3 "$D" merged_manifests/release 35 "" "$T3_ACT_PORT"
printf 'plugins { alias(libs.plugins.appPlugin) }\n' > "$D/app/build.gradle"; printf 'include(":app")\n' > "$D/settings.gradle"
mkdir -p "$D/app/gradle"; printf '[plugins]\nappPlugin = { id = "com.android.application", version = "8.5.0" }\n' > "$D/app/gradle/libs.versions.toml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^Note[.] GOOGLE-ADAPTIVE-TIER3-ORIENTATION-LOCK ' <<< "$OUT" && bad "2415 a catalog outside the settings root is not used" || ok "2415 a catalog outside the settings root is not used"
mkdir -p "$D/gradle"; mv "$D/app/gradle/libs.versions.toml" "$D/gradle/libs.versions.toml"
printf 'include(":app")\ndependencyResolutionManagement { versionCatalogs { libs { from(files("other.toml")) } } }\n' > "$D/settings.gradle"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^Note[.] GOOGLE-ADAPTIVE-TIER3-ORIENTATION-LOCK ' <<< "$OUT" && bad "2415 a settings file that redefines catalogs is uncertain" || ok "2415 a settings file that redefines catalogs is uncertain"
rm -rf "$D"
t3_gradle silent "a dollar-slashy string beside a non-Android plugin stays uncertain" 'plugins { id "myorg.android.lib" }
def example = $//
apply plugin: "com.android.application"
// /$'
t3_gradle silent "an apply plugin line guarded by an unbraced if is uncertain" 'plugins { id "myorg.android.lib" }
if (false)
    apply plugin: "com.android.application"'
# Kotlin control flow such as when also leaves the module uncertain.
D="$(mktemp -d)"; mk_tier3 "$D" merged_manifests/release 35 "" "$T3_ACT_PORT"
rm -f "$D/app/build.gradle"; printf 'plugins { id("com.android.application") }\nval flavour = when (1) { 1 -> "a"; else -> "b" }\n' > "$D/app/build.gradle.kts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^Note[.] GOOGLE-ADAPTIVE-TIER3-ORIENTATION-LOCK ' <<< "$OUT" && bad "2415 a Kotlin when expression in the build file is uncertain" || ok "2415 a Kotlin when expression in the build file is uncertain"
rm -rf "$D"
t3_gradle silent "an apply plugin wrapped in false and is uncertain" 'plugins { id "myorg.android.lib" }
false && (
apply(plugin: "com.android.application")
)'
t3_gradle silent "an apply plugin wrapped in true or is uncertain" 'plugins { id "myorg.android.lib" }
true || (
apply plugin: "com.android.application"
)'
t3_gradle silent "an apply plugin line inside brackets is uncertain" 'plugins { id "myorg.android.lib" }
def unused = [
apply plugin: "com.android.application"
]'
t3_gradle silent "an apply plugin line after an early return is uncertain" 'plugins { id "myorg.android.lib" }
return
apply plugin: "com.android.application"'
t3_gradle silent "an apply plugin line continuing an expression is uncertain" 'plugins { id "myorg.android.lib" }
def unused = 1 +
apply plugin: "com.android.application"'
# A triple-quoted string nested in a template closes early, so any triple quote is uncertain.
D="$(mktemp -d)"; mk_tier3 "$D" merged_manifests/release 35 "" "$T3_ACT_PORT"
rm -f "$D/app/build.gradle"
printf '%s\n' 'plugins { id("java-library") }' 'val example = """${' '    """' 'apply(plugin = "com.android.application")' '"""' '}"""' > "$D/app/build.gradle.kts"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^Note[.] GOOGLE-ADAPTIVE-TIER3-ORIENTATION-LOCK ' <<< "$OUT" && bad "2415 a nested triple-quoted template is uncertain" || ok "2415 a nested triple-quoted template is uncertain"
rm -rf "$D"
# A merged manifest under two build folders is not classified by the outer module.
D="$(mktemp -d)"; mk_tier3 "$D" merged_manifests/release 35 "" "$T3_ACT_FREE"
N="$D/app/build/intermediates/staged/lib"; mkdir -p "$N/build/intermediates/merged_manifests/release"
printf 'plugins { id "com.android.library" }\n' > "$N/build.gradle"
printf '<manifest %s package="c.d"><uses-sdk android:targetSdkVersion="35"/><application>%s</application></manifest>\n' "$T3_NS" "$T3_ACT_PORT" > "$N/build/intermediates/merged_manifests/release/AndroidManifest.xml"
OUT="$(bash "$GUARD" "$D" 2>&1)"
grep -Eq '^Note[.] GOOGLE-ADAPTIVE-TIER3-ORIENTATION-LOCK ' <<< "$OUT" && bad "2415 a library nested under a build folder is not read as the app" || ok "2415 a library nested under a build folder is not read as the app"
rm -rf "$D"
t3_case fire   "a mixed-case sensorPortrait lock is reported" merged_manifests/release 35 "" "<activity android:name=\".Main\" android:screenOrientation=\"sensorPortrait\">$T3_LAUNCH</activity>"
# Issue #2468. An account trigger is a whole identifier piece, so logInterval or designInfo is not a login.
ad_case() {  # $1 expect fire|silent, $2 file name under App/, $3 source line
  local d; d="$(mk_rr_ios '' 'let x = 1')"
  printf '%s\n' "$3" > "$d/App/$2"
  rr_run "$d"
  if [ "$1" = fire ]; then
    rr_has 'APPLE-5.1.1-NO-ACCOUNT-DELETION' && ok "2468 fires. $3" || bad "2468 fires. $3 (rc=$RC)"
  else
    ! rr_has 'APPLE-5.1.1-NO-ACCOUNT-DELETION' && ok "2468 silent. $3" || bad "2468 silent. $3 (rc=$RC)"
  fi
  rm -rf "$d"
}
ad_case silent Log.swift 'struct Log { let logInterval: Int }'
ad_case silent Log.swift 'let logIndex = 0'
ad_case silent Log.swift 'func logInfo(_ s: String) {}'
ad_case silent Cat.swift 'let catalogInput = ""'
ad_case silent Ui.swift 'let designInfo = ""'
ad_case silent log.kt 'val logInterval = 5'
ad_case silent log.js 'const designInfo = {}; const catalogInput = 1;'
ad_case silent log.dart 'final logIndex = 0;'
ad_case fire A.swift 'class A { func signIn() {} }'
ad_case fire A.swift 'Button("Apple") { signInWithApple() }'
ad_case fire A.swift 'let logInButton = UIButton()'
ad_case fire A.swift 'Auth.auth().signIn(withEmail: e, password: p)'
ad_case fire A.swift 'api.createAccount(user)'
ad_case fire A.swift 'func signUp() {}'
ad_case fire A.swift 'struct LoginView: View { var body: some View { Text("x") } }'
ad_case fire A.swift 'let client = OAuthClient()'
ad_case fire A.swift 'import FirebaseAuth'
ad_case fire A.swift 'self._signIn()'
ad_case fire A.swift 'func logIn() {}'
ad_case fire A.swift 'let signIn2FA = true'
ad_case fire A.swift 'func signIntoAccount() {}'
ad_case fire A.swift 'func logIntoAccount() {}'
ad_case fire A.swift 'func resignIn() {}'
ad_case fire A.swift 'btnsignIn()'
ad_case fire A.m '[client signIn:credentials];'
ad_case fire a.js 'await firebase.auth().signInWithEmailAndPassword(e, p)'
ad_case fire a.js 'await supabase.auth.signInWithPassword({ email, password })'
ad_case fire a.kt 'auth.signInWithEmailAndPassword(e, p)'
ad_case fire a.js 'await signUp(email, password)'
ad_case fire a.dart 'await FirebaseAuth.instance.createAccount();'

# ===== #2505 cap sync copies capacitor.config.json into the native projects. The copy is no second app =====
mk_cap_synced() {  # a Capacitor app after cap sync, with the privacy manifest in its iOS app target
  local d; d="$(mktemp -d)"; mkdir -p "$d/src" "$d/ios/App/App.xcodeproj" "$d/ios/App/App/public" "$d/ios/App/Shared" "$d/android/app/src/main/assets/public"
  printf '{"name":"x","dependencies":{"@capacitor/core":"^8.0.0"}}' > "$d/package.json"
  printf 'export default { appId: "a.b", webDir: "dist" };\n' > "$d/capacitor.config.ts"
  printf '// project\n' > "$d/ios/App/App.xcodeproj/project.pbxproj"
  printf '%s' "$PLIST_EMPTY" > "$d/ios/App/App/Info.plist"; printf '%s' "$PLIST_EMPTY" > "$d/ios/App/App/PrivacyInfo.xcprivacy"
  printf 'let launched = UserDefaults.standard.bool(forKey: "launched")\n' > "$d/ios/App/Shared/Store.swift"
  printf 'android { namespace "a.b" }\n' > "$d/android/app/build.gradle"
  printf '<manifest></manifest>' > "$d/android/app/src/main/AndroidManifest.xml"
  echo "$d"
}
CAP_COPY='{"appId":"a.b","webDir":"dist"}'
D="$(mk_cap_synced)"; printf '%s' "$CAP_COPY" > "$D/ios/App/App/capacitor.config.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q '^Platforms\. iOS=1 Android=1' <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && ! grep -q 'APPLE-PRIVACY-MANIFEST-MISSING' <<<"$OUT" && ok "2505-1 the synced iOS config is no second app and the manifest beside it counts" || bad "2505-1 the synced iOS config is no second app and the manifest beside it counts (rc=$RC sections=$(grep -c '^App\. ' <<<"$OUT"))"
rm -f "$D/ios/App/App/PrivacyInfo.xcprivacy"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q 'APPLE-PRIVACY-MANIFEST-MISSING' <<<"$OUT" && [ "$RC" -eq 2 ] && ok "2505-2 a synced app with no privacy manifest still fires" || bad "2505-2 a synced app with no privacy manifest still fires (rc=$RC)"
rm -rf "$D"
D="$(mk_cap_synced)"; printf '%s' "$CAP_COPY" > "$D/android/app/src/main/assets/capacitor.config.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q '^Platforms\. iOS=1 Android=1' <<<"$OUT" && ! grep -q '^App\. ' <<<"$OUT" && ok "2505-3 the synced Android config is no second app" || bad "2505-3 the synced Android config is no second app (rc=$RC sections=$(grep -c '^App\. ' <<<"$OUT"))"
# A second Capacitor app below the root is still its own app, and its synced copy adds no third one.
mkdir -p "$D/apps/two/ios/App/App"; printf '%s' "$CAP_COPY" | tee "$D/apps/two/capacitor.config.json" > "$D/apps/two/ios/App/App/capacitor.config.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
[ "$(grep -c '^App\. ' <<<"$OUT")" -eq 2 ] && grep -q "^App\. $D/apps/two$" <<<"$OUT" && ok "2505-4 a nested Capacitor app is still scanned on its own" || bad "2505-4 a nested Capacitor app is still scanned on its own (rc=$RC sections=$(grep -c '^App\. ' <<<"$OUT"))"
# With no config in the folder above, the config in the native folder is the only one, so it still marks an app.
rm -f "$D/apps/two/capacitor.config.json"
OUT="$(bash "$GUARD" "$D" 2>&1)"; RC=$?
grep -q "^App\. $D/apps/two/ios/App/App$" <<<"$OUT" && ok "2505-5 a config with no Capacitor app above it still marks an app" || bad "2505-5 a config with no Capacitor app above it still marks an app (rc=$RC)"
rm -rf "$D"
echo ""
echo "app-store-compliance-guard-test: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
