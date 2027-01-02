# Rules. Privacy and data

22 rules in this category. Generated from data/rejection-patterns.json. Each rule names the guideline, the severity, what triggers it, and the fix.

## APPLE-5.1.1-MISSING-PRIVACY-POLICY

- Title. Missing privacy policy
- Platform. apple
- Guideline or policy. 5.1.1(i)
- Severity. critical
- Dates. Added 2026-06-06, last changed 2026-06-06
- What triggers it. No privacy policy URL in App Store Connect metadata and no in app privacy link reference in the codebase.
- How to fix it. Publish a privacy policy, link it in App Store Connect, and reach it from inside the app.
- Detection signals. privacyPolicy, privacy-policy, PrivacyPolicyURL

How to detect.

```bash
grep -rn 'privacyPolicy\|privacy-policy\|PrivacyPolicy' --include='*.swift' . || echo 'no privacy policy reference found'
```

## APPLE-5.1.1-MISSING-USAGE-DESCRIPTION

- Title. Sensitive framework linked without a usage description
- Platform. apple
- Guideline or policy. 5.1.1(ii)
- Severity. critical
- Dates. Added 2026-06-06, last changed 2026-06-06
- What triggers it. A sensitive framework or API is referenced in code but the matching NSxUsageDescription key is absent from Info.plist.
- How to fix it. Add the matching usage description key with a specific reason for every sensitive framework used.
- Detection signals. AVCaptureDevice, CLLocationManager, PHPhotoLibrary, CNContactStore, HKHealthStore

How to detect.

```bash
for k in NSCameraUsageDescription NSLocationWhenInUseUsageDescription NSPhotoLibraryUsageDescription NSContactsUsageDescription NSMicrophoneUsageDescription; do echo "$k"; plutil -extract "$k" raw */Info.plist 2>/dev/null || echo '  MISSING or empty'; done
```

## APPLE-5.1.1-NO-ACCOUNT-DELETION

- Title. Account creation without in app account deletion
- Platform. apple
- Guideline or policy. 5.1.1(v)
- Severity. critical
- Dates. Added 2026-06-06, last changed 2026-06-06
- What triggers it. Account creation or sign up code present but no delete account flow found.
- How to fix it. Add an in app account deletion flow for any app that supports account creation.
- Detection signals. signUp, createAccount, register
- Present means handled. deleteAccount, delete_account, account deletion

How to detect.

```bash
grep -rn 'createAccount\|signUp\|register' --include='*.swift' . && ! grep -rn 'deleteAccount\|delete_account\|account deletion' --include='*.swift' .
```

## APPLE-PRIVACY-MANIFEST-MISSING

- Title. Required reason APIs or third party SDKs without a privacy manifest
- Platform. apple
- Guideline or policy. Privacy Manifest
- Severity. critical
- Dates. Added 2026-06-06, last changed 2026-08-29
- What triggers it. Required reason API usage or a commonly used third party SDK is present but no PrivacyInfo.xcprivacy is bundled, or an SDK lacks its signed manifest. Enforced by Apple at upload since 2024.
- How to fix it. Add a PrivacyInfo.xcprivacy with NSPrivacyAccessedAPITypes and approved reason codes, list NSPrivacyTrackingDomains, and confirm every third party SDK ships its signed manifest.
- Detection signals. NSFileManager, UserDefaults, systemUptime, ProcessInfo, Firebase, Alamofire
- Present means handled. PrivacyInfo.xcprivacy, NSPrivacyAccessedAPITypes

How to detect.

```bash
find . -name 'PrivacyInfo.xcprivacy' | grep -q . || echo 'MISSING PrivacyInfo.xcprivacy'; find . -path '*/*.framework/*' -name 'PrivacyInfo.xcprivacy'   # each bundled SDK should ship one
```

## FLUTTER-PRIVACY-MANIFEST-MISSING

- Title. Flutter plugin touches required-reason APIs with no PrivacyInfo.xcprivacy
- Platform. apple
- Guideline or policy. 5.1.1
- Severity. critical
- Dates. Added 2026-08-05, last changed 2026-08-05
- What triggers it. pubspec.yaml present, a plugin known to touch required-reason APIs (permission_handler, image_picker, geolocator, device_info_plus, package_info_plus, shared_preferences, sqflite, firebase_*) is a dependency, and no PrivacyInfo.xcprivacy exists anywhere in the project.
- How to fix it. Add an app-level PrivacyInfo.xcprivacy and confirm each Flutter plugin ships its own (Flutter 3.19+ plugins mostly do). A missing plugin-level manifest is invisible to Apple unless the app manifest also declares that plugin reason code.
- Detection signals. pubspec.yaml, permission_handler, image_picker, firebase_

How to detect.

```bash
grep -q 'permission_handler\|image_picker\|geolocator\|firebase_' pubspec.yaml 2>/dev/null && ! find . -name 'PrivacyInfo.xcprivacy' | grep -q .
```

## GOOGLE-MISSING-PRIVACY-POLICY

- Title. Missing privacy policy
- Platform. google
- Guideline or policy. User Data
- Severity. critical
- Dates. Added 2026-06-06, last changed 2026-06-06
- What triggers it. No privacy policy URL set in the Play Console store listing while the app collects user data.
- How to fix it. Publish a privacy policy and set its URL in the Play Console store listing.
- Detection signals. privacyPolicy, privacy-policy

How to detect.

```bash
grep -rn 'privacyPolicy\|privacy-policy' . || echo 'set a privacy policy URL in the Play listing'
```

## RN-PRIVACY-MANIFEST-MISSING

- Title. React Native native module touches required-reason APIs with no PrivacyInfo.xcprivacy
- Platform. apple
- Guideline or policy. 5.1.1
- Severity. critical
- Dates. Added 2026-08-05, last changed 2026-08-05
- What triggers it. package.json depends on react-native or expo, native modules with required-reason API usage are present (Firebase, AsyncStorage, expo-file-system), and no PrivacyInfo.xcprivacy exists.
- How to fix it. Add an app-level PrivacyInfo.xcprivacy. Native modules bundled transitively via JS deps each need their own manifest aggregated in the final IPA.
- Detection signals. @react-native-firebase, AsyncStorage, expo-file-system

How to detect.

```bash
grep -qE '"react-native"|"expo"' package.json 2>/dev/null && grep -rn 'Firebase\|AsyncStorage\|expo-file-system' --include='*.ts' --include='*.tsx' . 2>/dev/null && ! find . -name 'PrivacyInfo.xcprivacy' | grep -q .
```

## WEB-COOKIE-CONSENT

- Title. Setting non-essential cookies without prior cookie consent
- Platform. web
- Guideline or policy. ePrivacy Directive
- Severity. critical
- Dates. Added 2026-07-26, last changed 2026-07-26
- What triggers it. Writing to document.cookie or cookieStore without checking if the user accepted cookies via a cookie consent banner.
- How to fix it. Implement a compliant Cookie Consent banner that blocks non-essential cookies until the user gives explicit consent.
- Detection signals. document.cookie, setCookie, cookieStore, js-cookie, cookieConsent
- Present means handled. cookieBanner, cookieConsentBanner, acceptCookies, cookiePreferences

How to detect.

```bash
grep -rn 'document.cookie\|setCookie\|cookieStore\|js-cookie\|cookieConsent' --include='*.js' --include='*.ts' --include='*.html' . && ! grep -rn 'cookieBanner\|cookieConsentBanner\|acceptCookies\|cookiePreferences' .
```

## APPLE-MANIFEST-UNREADABLE

- Title. Privacy manifest in the built app cannot be read
- Platform. apple
- Guideline or policy. Privacy Manifest
- Severity. critical
- Dates. Added 2027-01-01, last changed 2027-01-01
- What triggers it. A PrivacyInfo.xcprivacy in the built app is not a valid property list. Read from the built file by `python3 scripts/artifact-audit.py <file>`, because source code does not show it.
- How to fix it. Check the file with plutil -lint, correct it, or update the SDK that ships it.
- Detection signals. PrivacyInfo.xcprivacy

How to detect.

```bash
python3 scripts/artifact-audit.py App.ipa   # the built file, not the source
```

## ANDROID-ACCOUNT-DELETION-URL

- Title. Account creation without in app deletion and a data deletion URL
- Platform. google
- Guideline or policy. User Data
- Severity. high
- Dates. Added 2026-06-06, last changed 2026-06-06
- What triggers it. Account creation present but no in app delete path and no web data deletion URL.
- How to fix it. Provide in app account deletion and set a public data deletion URL in the Play Console listing.
- Detection signals. signUp, createAccount, register
- Present means handled. deleteAccount, delete_account, account deletion

How to detect.

```bash
grep -rn 'createAccount\|signUp\|register' --include='*.kt' --include='*.java' . && ! grep -rn 'deleteAccount\|delete_account' .   # also set a data deletion URL in the Play listing
```

## APPLE-5.1.1-UNNECESSARY-DATA

- Title. Requiring personal data not relevant to core functionality
- Platform. apple
- Guideline or policy. 5.1.1
- Severity. high
- Dates. Added 2026-06-06, last changed 2026-06-06
- What triggers it. A registration or onboarding form requires phone number, gender, marital status, date of birth, or home address when it is not essential to the core feature. Relevance is contextual.
- How to fix it. Make non essential personal fields optional. Require only data directly relevant to the core feature. Source. truongduy2611 unnecessary_data rule.
- Detection signals. phone, gender, marital, date of birth, birthdate, address

How to detect.

```bash
grep -rni 'phone\|gender\|marital\|date.of.birth\|birthdate\|address' --include='*.swift' . | grep -i 'required\|validator\|isRequired'
```

## APPLE-5.1.1-VAGUE-PURPOSE-STRING

- Title. Generic or empty permission purpose string
- Platform. apple
- Guideline or policy. 5.1.1(ii)
- Severity. high
- Dates. Added 2026-06-06, last changed 2026-06-06
- What triggers it. An NSxUsageDescription key in Info.plist is empty or carries a generic value such as needs access or required.
- How to fix it. Write a specific purpose string naming the real feature that uses each permission.
- Detection signals. NSCameraUsageDescription, NSLocationWhenInUseUsageDescription, NSPhotoLibraryUsageDescription, NSMicrophoneUsageDescription, NSContactsUsageDescription

How to detect.

```bash
for k in NSCameraUsageDescription NSLocationWhenInUseUsageDescription NSPhotoLibraryUsageDescription NSContactsUsageDescription; do v=$(plutil -extract "$k" raw */Info.plist 2>/dev/null); echo "$k = $v"; done   # flag empty or generic values like 'required'
```

## APPLE-5.1.2-AI-NO-CONSENT-MODAL

- Title. Personal data shared with third party AI without consent modal
- Platform. apple
- Guideline or policy. 5.1.2(i)
- Severity. high
- Dates. Added 2026-06-06, last changed 2026-06-06
- What triggers it. A third party AI or LLM SDK is present and personal data may be sent without a consent modal naming the provider.
- How to fix it. Show a consent modal naming the AI provider and data types before any personal data leaves the app.
- Detection signals. OpenAI, anthropic, gemini, completion, chat/completions
- Present means handled. consent, data sharing modal

How to detect.

```bash
grep -rni 'api.openai.com\|anthropic\|generativelanguage\|chat/completions' . && ! grep -rni 'consent' .
```

## APPLE-5.1.2-MISSING-ATT

- Title. Tracking SDK without App Tracking Transparency
- Platform. apple
- Guideline or policy. 5.1.2(i)
- Severity. high
- Dates. Added 2026-06-06, last changed 2026-06-06
- What triggers it. A tracking or advertising SDK is present but ATTrackingManager request is not called and NSUserTrackingUsageDescription is absent.
- How to fix it. Call the ATT prompt before any cross app tracking and add the tracking usage description.
- Detection signals. AppsFlyer, Adjust, Branch, FacebookSDK, IDFA, ASIdentifierManager
- Present means handled. ATTrackingManager, NSUserTrackingUsageDescription

How to detect.

```bash
grep -rn 'AppsFlyer\|Adjust\|FBSDK\|advertisingIdentifier\|ASIdentifierManager' --include='*.swift' . && ! grep -rn 'ATTrackingManager\|NSUserTrackingUsageDescription' .
```

## APPLE-ACCOUNT-DELETION-WEAK

- Title. Account deletion is a mailto or deactivate only flow
- Platform. apple
- Guideline or policy. 5.1.1(v)
- Severity. high
- Dates. Added 2026-06-06, last changed 2026-06-06
- What triggers it. The only account removal path is a mailto link, a web form the user must leave the app to reach, or a deactivate that does not delete.
- How to fix it. Provide genuine in app deletion of the account and its data, not a deactivate or an external form.
- Detection signals. mailto:, deactivate, contact us to delete

How to detect.

```bash
grep -rl --null 'deleteAccount\|delete account' --include='*.swift' . | xargs -0 grep -n 'mailto:\|deactivate' ; grep -rlq 'deleteAccount\|delete account' --include='*.swift' . && grep -rnE '(accounts?|users?|me|profile|self|members?)/deactivate|"/?(api/)?(v[0-9]+/)?deactivate["?/]|deactivate(Account|User|Me|Profile)|([Dd]elet|[Rr]emov|[Aa]ccount).*mailto:|mailto:[^"]*([Dd]elet|[Rr]emov|[Aa]ccount)' --include='*.swift' .   # deletion must truly delete. The guard also follows the deleting function into the code it calls across files. It narrows the finding only when the deleting function is called, or handed to a call, outside its own definition and tests in code a Release build can reach (not under #if DEBUG, a simulator check, a preview or __DEV__, and inside a type, component, widget or named function, each needing a chain of references from an app entry point or top level code, where a member counts through its type only when the framework calls it; any #if naming DEBUG or the simulator, and any statement naming __DEV__ or kDebugMode, does not count; a use whose reachability cannot be shown gives no clearance), that code makes a real account deletion call outside debug only code and outside a nested function nothing calls, in a definition something calls (a method found by name counts only when a call to it names its own type or a value not typed as another type), such as an HTTP DELETE that a send call in the same code actually sends, on the signed in account itself (/me, /users/me, /account, users/{id} only when the argument in the id position, at a call a Release build reaches, is the id of the signed in user or a local or parameter of its caller that carries it, never /devices/me or /users/{friendId}), a Firebase user delete, an admin delete whose first argument is the signed in user, or a POST to an account delete path, and nothing weak is reachable. Every file holding a use of the deletion, and the file defining it, is read in full, so any weak path in them is followed. A constant whose value cannot be found is never vouched for. A keychain, cache, file, photo, device or token delete, a POST that deletes a sub resource of the user, a call inside a comment, a string or a template literal, a local set to the user id only in debug code or later reassigned, a DELETE method set on a request nothing sends afterwards (a send of some other request, a send before the method is set, a later method change, or an app helper handed the method does not count), a url literal or string that does not build the sent request, a request replaced or given a new url after its method is set, code after a return or throw in the same block, a call reached only from dead code, a deleteAccount defined on more than one type, a delete path under another user, code or a use that may never run (any #if naming false or 0, any line holding if false, and text between triple quotes count as never running), a deleteAccount variant nothing uses, and an admin delete of some other user are not evidence. A function counts as used only when it is called, handed to a call, or rendered as a JSX tag, never through a bare stored reference, and a call that proves a definition must itself run in Release. An account deactivate endpoint (a users, accounts or me path, a bare /deactivate, or deactivateAccount) anywhere still counts, a device or sensor one does not. Clean needs positive proof: every file holding the reached code, a type it names, or a JS, TS or Dart file it imports is scanned whole, so a weak token in a one line declaration is weak; a call that may land in Objective-C, C, C++, Java in an iOS app or a native bridge, a definition present but not understood, or a use inside an object literal or stored closure gives no clearance; units are bounded by brace position, not by line. Otherwise any mailto: or deactivate in the app counts
```

## APPLE-PRIVACY-NUTRITION-LABELS

- Title. Missing Privacy Nutrition Labels data type declarations
- Platform. apple
- Guideline or policy. 5.1.1
- Severity. high
- Dates. Added 2026-07-26, last changed 2026-07-26
- What triggers it. Collecting sensitive user data (e.g. email, phone, name, coordinates) but missing the privacyNutritionLabels declaration or proper nutrition disclosure references.
- How to fix it. Update the app privacy manifest (PrivacyInfo.xcprivacy) with NSPrivacyCollectedDataTypes and complete corresponding Nutrition Labels in App Store Connect.
- Detection signals. email, phoneNumber, userName, location, coordinates
- Present means handled. NSPrivacyCollectedDataTypes, privacyNutritionLabels, privacy-nutrition-labels

How to detect.

```bash
grep -rn 'email\|phoneNumber\|userName\|location\|coordinates' --include='*.swift' . && ! grep -rn 'NSPrivacyCollectedDataTypes\|privacyNutritionLabels\|privacy-nutrition-labels' .
```

## BOTH-FINGERPRINTING

- Title. Device fingerprinting to track users
- Platform. both
- Guideline or policy. Apple 5.1.2, Google Device and Network Abuse
- Severity. high
- Dates. Added 2026-06-06, last changed 2026-06-06
- What triggers it. Building a persistent device fingerprint from hardware or settings to identify users. Apple bans this regardless of ATT consent.
- How to fix it. Do not fingerprint. Use the platform advertising identifier with consent where tracking is genuinely needed.
- Detection signals. fingerprint, deviceFingerprint, canvas fingerprint, identifierForVendor cross app

How to detect.

```bash
grep -rni 'fingerprint\|deviceFingerprint\|canvas fingerprint' .
```

## IONIC-PRIVACY-MANIFEST-MISSING

- Title. Capacitor/Cordova plugin wrapping a native SDK with no PrivacyInfo.xcprivacy
- Platform. apple
- Guideline or policy. 5.1.1
- Severity. high
- Dates. Added 2026-08-05, last changed 2026-08-05
- What triggers it. Capacitor/Cordova plugins are present and no PrivacyInfo.xcprivacy exists anywhere in the project.
- How to fix it. Capacitor plugin manifest support is less standardized than Flutter's. Verify each plugin wrapping a native SDK (camera, geolocation, ads) ships PrivacyInfo.xcprivacy, and add the app-level one.
- Detection signals. @capacitor/, Capacitor.

How to detect.

```bash
grep -rq '@capacitor/\|Capacitor\.' --include='*.ts' . 2>/dev/null && ! find . -name 'PrivacyInfo.xcprivacy' | grep -q .
```

## APPLE-5.1.1-RESCIND-CONSENT-UNHANDLED

- Title. Declared Age Range used without handling RESCIND_CONSENT
- Platform. apple
- Guideline or policy. 5.1.1 and the age assurance framework (developer.apple.com/support/age-assurance)
- Severity. high
- Dates. Added 2026-09-05, last changed 2026-09-05
- What triggers it. The app reads Declared Age Range but never handles the RESCIND_CONSENT App Store Server Notification. When a parent withdraws consent Apple prevents the app from launching, and any server-side minor data or entitlement keyed to the withdrawn consent stays live.
- How to fix it. Subscribe to App Store Server Notifications, handle RESCIND_CONSENT by revoking the minor's session and deleting consent-scoped data, and build against the iOS 26.2 SDK with Xcode 26.2 (17C52) or later, which Apple requires for all age assurance technologies.
- Detection signals. DeclaredAgeRange, AgeRangeService
- Present means handled. RESCIND_CONSENT, rescindConsent

How to detect.

```bash
grep -rqn 'DeclaredAgeRange\|AgeRangeService' . && ! grep -rqn 'RESCIND_CONSENT\|rescindConsent' .
```

## APPLE-SDK-PRIVACY-MANIFEST-MISSING

- Title. Listed SDK without its own privacy manifest
- Platform. apple
- Guideline or policy. Third-party SDK requirements (ITMS-91061)
- Severity. high
- Dates. Added 2027-01-01, last changed 2027-01-01
- What triggers it. Apple names the SDKs that must carry their own privacy manifest (https://developer.apple.com/support/third-party-SDK-requirements/). It applies to a new app, and to an update that adds the SDK. The framework in the built app holds no PrivacyInfo.xcprivacy. Adding the entries to the app's own manifest does not fix it. Read from the built file by `python3 scripts/artifact-audit.py <file>`, because source code does not show it.
- How to fix it. Update the SDK to a version whose maker ships the manifest.
- Detection signals. Frameworks/*.framework, PrivacyInfo.xcprivacy

How to detect.

```bash
python3 scripts/artifact-audit.py App.ipa   # the built file, not the source
```

## APPLE-5.1.1-PRE-PROMPT-ALLOW-BUTTON

- Title. Possible pre-permission screen with a button titled Allow
- Platform. apple
- Guideline or policy. 5.1.1(iv)
- Severity. medium
- Dates. Added 2026-11-22, last changed 2026-11-22
- What triggers it. Automated. The guard flags a button titled Allow or Allow plus a noun (SwiftUI Button with a string title, UIKit or Objective-C setTitle, or a React Native Button title) in an Apple source file that also requests a permission. It ignores comments in the common forms and Android-only files. A comment marker inside a Swift multiline raw string or a JavaScript regex literal can hide a button, and a comment inside a template literal interpolation can still be read. A button and a request in one file is evidence, not proof, so the finding is reported as possible. A permission requested from another file, and a SwiftUI button whose label is a separate Text view, are not seen. Manual. A Close or Cancel action on the pre-alert screen, an incentive, or an image of the system alert. Apple's Human Interface Guidelines say a custom screen that takes advantage of quick taps to influence the choice leads to rejection.
- How to fix it. Give the pre-alert screen one button titled Continue or Next that opens the system alert, with no incentive and no image of the alert. Do not offer Close or Cancel there, unless the screen also collects legally required consent, which Apple allows. Where possible, offer a way to use the app without the permission (5.1.1(iv)). A Settings toggle or a plain label that says Allow is fine. Sources. https://developer.apple.com/design/human-interface-guidelines/privacy, https://developer.apple.com/app-store/review/guidelines/#5.1.1

## APPLE-SDK-PRIVACY-MANIFEST-INVALID

- Title. Library privacy manifest that does not follow Apple's format
- Platform. apple
- Guideline or policy. Privacy Manifest
- Severity. medium
- Dates. Added 2027-01-01, last changed 2027-01-01
- What triggers it. A library in the built app ships a PrivacyInfo.xcprivacy with a missing or wrong entry. Well known libraries ship such manifests and their apps are in the store, so this is a warning. Read from the built file by `python3 scripts/artifact-audit.py <file>`, because source code does not show it.
- How to fix it. Update the library. If Apple names it in an email after the upload, its maker has to correct it.
- Detection signals. PrivacyInfo.xcprivacy

How to detect.

```bash
python3 scripts/artifact-audit.py App.ipa   # the built file, not the source
```
