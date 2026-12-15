# Platform Mechanics Hard Rules (2026). Apple and Android

This document covers the platform-mechanics and newer-policy gaps that sit alongside the legal layer ([EU-REGULATORY-2026.md](EU-REGULATORY-2026.md), [GLOBAL-REGULATORY-2026.md](GLOBAL-REGULATORY-2026.md)) and the base rejection maps. These are current, common, and blocking causes that the base playbook did not carry. Every item is dated and sourced. Several dates and versions move, so re-verify against the cited source before relying on a figure. Items that could not be confirmed against a primary source are labelled unverified in the last section.

## 1. Apple platform mechanics

### 1.1 macOS notarization for distribution outside the Mac App Store (HARD)

An app distributed with a Developer ID (not through the Mac App Store) must be notarized or Gatekeeper blocks it. The four steps. build with every executable and dylib signed. sign with a Developer ID certificate plus a secure timestamp and the hardened runtime. submit with `xcrun notarytool` and wait for the ticket. staple with `xcrun stapler`. A bare executable cannot be notarized. it is wrapped in a ZIP, DMG, or PKG container first.

- The original Developer ID Certification Authority expires on 1 February 2027, re-read 13 December 2026. Installer packages (.pkg) signed with a certificate it issued no longer install from that day, so create a Developer ID certificate from the Developer ID Certification Authority (G2), choosing the G2 Sub-CA when asked for the intermediary, and re-sign them. Xcode 11.4 or earlier must be updated first. A Mac app already signed and notarized with a secure timestamp keeps working and needs no action. Deadline ID APPLE-DEVELOPER-ID-SUBCA-EXPIRY-2027. [Apple](https://developer.apple.com/news/?id=w4atic4c)
- Hardened runtime is a notarization prerequisite (enable the capability and declare the needed entitlements).
- The signing form is `codesign --options runtime --timestamp -s "Developer ID Application: NAME (TEAMID)" <App>` (the `--options runtime` flag is the hardened runtime, `--timestamp` is the secure timestamp).
- Submit `xcrun notarytool submit <container> --apple-id ... --team-id TEAMID --password <app-specific-password> --wait`, then `xcrun stapler staple <App>`.
- What breaks. an app that is not stapled fails to launch on an offline Mac, because Gatekeeper cannot fetch the ticket. an app that is not notarized at all shows the "Apple cannot check it for malicious software" or "app is damaged" dialog and is blocked on stricter policies.

Sources. [Apple notarizing macOS software](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution), [Apple Developer ID](https://developer.apple.com/developer-id/), [Apple customizing the notarization workflow](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow).

### 1.2 Guideline 4.2 minimum functionality and 4.3 spam or duplicate (HARD, top rejection bucket)

- 4.2 Minimum Functionality. an app includes features, content, and UI that lift it beyond a repackaged website. a thin web view or wrapper is rejected. web tech (WebView, React Native) is allowed only when the result feels native and has lasting value. Placeholder or incomplete content that reads as unfinished is rejected.
- 4.3(a) Spam or duplicate. apps that provide the same feature set as other apps and only vary in content or language are treated as spam. Submitting multiple similar apps, or repackaging one app many times, triggers this.
- 4.3(b) Copycat. cloning or imitating another developer's app.
- June 2026 tightening. Apple strengthened 4.3 and named saturated categories (dating, flashlight, sound effects, wallpaper, simple timers, fortune telling). New submissions in these categories are not accepted unless they offer a materially different or improved experience, and Apple may remove existing apps in these categories that are not updated, improved, or attracting customers.

Sources. [Apple App Review Guidelines](https://developer.apple.com/app-store/review/guidelines/), [Apple 8 June 2026 guideline update, 4.3(b) clarified with examples](https://developer.apple.com/news/?id=a233fmpw), [MacRumors on the 4.3 saturation tightening](https://www.macrumors.com/2026/06/09/app-store-guidelines-low-quality-apps/).

### 1.3 Reader apps, the External Link Account Entitlement (Guideline 3.1.3(a))

A reader app provides magazines, newspapers, books, audio, music, or video as its primary function. The optional External Link Account Entitlement lets it include one informational link to a developer-owned site to create or manage an account. Conditions to qualify. the eligible content is the primary function. sign-in to an externally-created account. access to previously purchased content when signed in. NO in-app purchase offered while the entitlement is used. no real-time person-to-person services (tutoring, medical, fitness). Link rules, all required. links to a site you own. opens the default browser in a new window, not a web view. https scheme with no query or extra URL parameters. no redirects. defined statically in Info.plist before submission. shown once per page with standard HTML styling. Entitlement identifier `com.apple.developer.storekit.external-link.account` (iOS 16 or later). earlier OS uses Apple's exact modal sheet.

Source. [Apple reader apps](https://developer.apple.com/support/reader-apps/).

### 1.4 France ANSSI encryption declaration (beyond ITSAppUsesNonExemptEncryption)

Apple's export-compliance documentation matrix.

| Encryption in use | Documentation required |
|---|---|
| Apple OS crypto only | none in App Store Connect |
| An industry-standard algorithm not provided by Apple's OS | upload a French encryption declaration in App Store Connect, if distributing in France |
| A proprietary algorithm not accepted by IEEE, IETF, or ITU | upload both a US CCATS and the French encryption declaration |

The French declaration is required only when distributing on the French App Store, uploaded in App Store Connect, and the authority is ANSSI. Banking and Medical apps are exempt. `ITSAppUsesNonExemptEncryption` in Info.plist avoids re-answering the encryption question each submission. Note. the US annual self-classification report to BIS is an EAR obligation, not an App Store Connect field, so it is an external legal item to track, not a store check.

Source. [Apple export compliance documentation for encryption](https://developer.apple.com/help/app-store-connect/reference/export-compliance-documentation-for-encryption/).

### 1.5 Content-rights declaration in App Store Connect (maps to Guideline 5.2)

App Store Connect asks, before each submission, whether the app contains, shows, or accesses third-party content. If yes, the developer must hold the rights under the laws of each country the app is available in, and must be able to provide proof of rights to Apple (attach supporting documents in App Review notes). Source. [Apple App Information reference](https://developer.apple.com/help/app-store-connect/reference/app-information/app-information/).

### 1.6 visionOS, watchOS, and tvOS submission specifics

- visionOS App Motion. if the app contains movement such as quick turns or sudden camera changes, indicate it in App Store Connect. the product page then shows a motion badge for motion-sensitive users.
- visionOS Developer Capture. screenshots and previews use the Developer Capture feature in Reality Composer Pro, not a Control Center screen recording (which is foveated and low resolution).
- SDK minimums, effective 28 April 2026. watchOS apps build with the watchOS 26 SDK, tvOS apps with the tvOS 26 SDK, all with Xcode 26, the same deadline as iOS 26 and visionOS 26.
- SDK minimums, from April 2027. uploads must be built with the iOS 27, iPadOS 27, tvOS 27, visionOS 27, or watchOS 27 SDK or later. Apple has named the month and not the day, tracked as 1 April 2027 in the deadline data. macOS is not in Apple's list. Xcode 27 shipped as a Release Candidate on 9 September 2026.
- App completeness (Guideline 2.1) and the privacy declarations apply to every platform, including watchOS and tvOS. Pull the exact per-device screenshot and asset dimensions live from the App Store Connect screenshot-spec page, as they change per device. The 9 September 2026 update added iPhone Duo (outer display 1398 x 2034, inner display 2007 x 2853), iPhone 18 Pro Max (1260 x 2736), iPhone 18 Pro (1179 x 2556), Apple Watch Ultra 4 (422 x 514), and Apple Watch Series 12 (416 x 496). Since 5 October 2026 App Store Connect accepts iPhone Duo screenshots, and from April 2027 they are required for any app using the iOS 27.1 SDK or later (deadline APPLE-IPHONE-DUO-SCREENSHOTS-REQ). Today the required iPhone size is at least one screenshot for iPhone with Dynamic Island (medium display), 1179 x 2556 or 1206 x 2622 portrait, plus at least one iPad 13 inch screenshot when the app supports iPadOS, and watch screenshots use one size across every localization.

Sources. [Apple submit visionOS apps](https://developer.apple.com/visionos/submit/), [Apple SDK minimums 28 April 2026](https://developer.apple.com/news/?id=ueeok6yw), [Apple submissions open for the 27 OS family, April 2027 SDK floor](https://developer.apple.com/news/?id=k1mtkt1k), [App Store Connect screenshot specifications](https://developer.apple.com/help/app-store-connect/reference/app-information/screenshot-specifications), [App Store Connect release notes](https://developer.apple.com/help/app-store-connect/release-notes/).

### 1.7 In-App Events, Custom Product Pages, and the submission-concurrency limit

- In-App Events. up to 10 live at a time, up to 15 approved per app, each reviewed as a submission item against the guidelines.
- Custom Product Pages. up to 70 additional product-page versions, metadata reviewed independently of an app update and still bound by the guidelines.
- Submission concurrency. a platform can have at most two submissions under review at once, one with an app version and one with items (events or custom product pages) that carry no version.
- StoreKit External Purchase entitlements are region-gated. the `allowed-regions` entitlement array must match the entitlement Apple granted (EU, and South Korea for external purchase, plus the separate US external-link path). Check the presence and configuration of the entitlement, not the fee math, which is fluid.

Sources. [Apple In-App Events](https://developer.apple.com/help/app-store-connect/manage-submissions-to-app-review/submit-an-in-app-event/), [Apple Custom Product Pages](https://developer.apple.com/app-store/custom-product-pages/), [Apple StoreKit external purchase](https://developer.apple.com/documentation/storekit/external-purchase).

### 1.8 iPhone Duo readiness (foldable iPhone, ships 23 October 2026)

Deadline ID APPLE-IPHONE-DUO-LAUNCH, tracked in issue #724. iPhone Duo has a 5.4 inch outer display and a 7.6 inch inner display joined by a hinge, a front camera on each, and launches on iOS 27.1. Pre-orders open 16 October 2026 and it ships 23 October 2026. Apple does not require a Duo rebuild to stay on the store, but an app that ignores the form factor looks broken on it.

- Build. Apps built with Xcode 26 or earlier run but do not extend under the status bar and camera. Build with Xcode 27.1 (beta from 18 September 2026) and the iOS 27.1 SDK, which ships the iPhone Duo simulator. Test the outer display, the inner display fully open, the inner display partially folded, and each rotation.
- Resize, never assume a size. Use size classes (compact width on the outer display, regular width on the inner) and scene or container bounds. Apple says not to use `userInterfaceIdiom` or `UIInterfaceOrientation` for layout decisions, and not to size views from fixed iPhone dimensions or screen dimensions.
- Reserved regions. The outer front camera always occludes content, the inner front camera does when active, and the folding region divides the inner display when partially open. System containers (split views, navigation stacks, sheets, alerts, context menus) adapt on their own. Custom views read `ReservedRegion` from the geometry proxy in SwiftUI or the view in UIKit and move content clear of them. `ArrangementView` (SwiftUI) and `UIArrangementViewController` (UIKit) lay out a primary and secondary view around the fold.
- Vertical bars. On the outer display, and for trailing views on the inner display, the system presents navigation bars, toolbars, and tab bars vertically on the side. Only bars supplied through `NavigationStack`, `NavigationSplitView`, or a navigation controller get this. A hand-built `UIToolbar`, `UINavigationBar`, or `UITabBar` does not. A toolbar item with a title and no icon, or with a custom view, is never shown vertically, so give every item both an icon and a title.
- Same function in every pose. Controls can move or overflow, but the same controls and content stay reachable whether the phone is open or closed. Games may lock orientation but must fill the display as the pose changes.
- Camera apps. Opening, closing, or rotating the phone can move the app to the other display and flip which way the active camera faces. Choose cameras by the direction they face.
- App Store assets. Screenshot specifications exist (outer 1398 x 2034, inner 2007 x 2853, both orientations). Since 5 October 2026 App Store Connect accepts iPhone Duo optimized apps and Duo screenshots, a product page with Duo screenshots shows a badge that the app is optimized for iPhone Duo, and a preview tool in App Store Connect shows how screenshots and metadata look on Duo. From April 2027 iPhone Duo screenshots are required for any app using the iOS 27.1 SDK or later (the screenshot specification page scopes the rule to that SDK), tracked as APPLE-IPHONE-DUO-SCREENSHOTS-REQ on 1 April 2027 because Apple has named the month only. No Duo-specific App Review guideline has been published, so none is enforced here. Re-check before claiming one.

Sources. [Apple Newsroom, iPhone Duo announcement](https://www.apple.com/newsroom/2026/09/apple-unveils-iphone-duo/), [Preparing your app for iPhone Duo](https://developer.apple.com/documentation/technologyoverviews/preparing-your-app-for-iphone-duo), [Designing for iPhone Duo (HIG)](https://developer.apple.com/design/human-interface-guidelines/designing-for-iphone-duo), [Get ready for iPhone Duo](https://developer.apple.com/iphone-duo/), [Prepare and submit your apps for iPhone Duo, 5 October 2026](https://developer.apple.com/news/?id=kkphp5qo), [App Store Connect release notes](https://developer.apple.com/help/app-store-connect/release-notes/), [Screenshot specifications](https://developer.apple.com/help/app-store-connect/reference/app-information/screenshot-specifications).

## 2. Google Play and Android mechanics

### 2.1 Android developer verification (identity, all Android apps including sideloaded)

A device-level service checks whether an installed app is registered to a verified developer identity, for all Android apps on certified devices, including sideloaded and alternative-store apps, not only Play Store apps. Timeline. verification opened to all developers in March 2026. the verifier service began auto-installing on devices in June 2026. registration by a verified developer becomes required to install or update apps on certified devices in Brazil, Indonesia, Singapore, and Thailand from 30 September 2026, with participating stores including Google Play, Samsung, Xiaomi, and others. The global rollout begins in January 2027 with Google Play, Galaxy Store, Honor, Oppo, Xiaomi, Transsion, and Vivo, then expands over several months to all countries and all installation sources on certified Android devices. Google published the month only, so the date is tracked as 1 January 2027 (ANDROID-DEVELOPER-VERIFICATION-GLOBAL-2027) and must be re-checked when Google names the day. A student or hobbyist can use a limited distribution account, with no fee and no government ID, to share to 50 authorized devices, expanded from 20. The Android Developer ID Status API and the Android Developer Console API register apps from continuous integration, and an advanced flow lets an experienced user sideload an unregistered app from outside the participating stores after accepting the risk. Consequence. after protections are live in a country, an app from an unverified developer cannot be installed or updated on a certified device through a participating store. The advanced flow, where an experienced user accepts the risk, applies only to sideloading outside the stores that require verification.

Sources. [Expanding Android developer verification in 2027](https://developer.android.com/blog/posts/android-developer-verification-2027), [Android developer verification](https://developer.android.com/developer-verification), [Android developer verification, June 2026](https://android-developers.googleblog.com/2026/06/android-developer-verification.html), [Android verification rolling out to all developers](https://android-developers.googleblog.com/2026/03/android-developer-verification-rolling-out-to-all-developers.html).

### 2.2 Foreground Service types, Android 14 (API 34) and later (HARD)

An app targeting API 34 or later that runs a foreground service must declare `android:foregroundServiceType` in the manifest AND hold the matching `FOREGROUND_SERVICE_*` permission. a missing permission throws a runtime exception and the service cannot start. Separately, the Play Console requires a foreground-service-types declaration on the App content page for each type, including a description, the user impact if deferred, a demo video, and a mapped use case. a missing Play declaration is an update rejection under the Device and Network Abuse policy. Related. `USE_FULL_SCREEN_INTENT` on API 34 or later is auto-granted only for alarm and calling apps. all others declare it in Play Console or request it at runtime and degrade gracefully.

Sources. [Android FGS types required](https://developer.android.com/about/versions/14/changes/fgs-types-required), [Play Console FGS declaration](https://support.google.com/googleplay/android-developer/answer/13392821?hl=en).

### 2.3 Play Integrity API and the SafetyNet retirement (HARD)

SafetyNet Attestation is fully shut down (turndown completed 31 January 2025). all attestation and anti-abuse checks must use the Play Integrity API. An app that still calls `com.google.android.gms:play-services-safetynet` is calling a dead service. Verify the server checks the Play Integrity verdict with `requestHash` request-binding. Source. [Play Integrity API](https://developer.android.com/google/play/integrity).

### 2.4 Play Billing Library minimum version (HARD)

By 31 August 2026, all new apps and updates to existing apps must use Play Billing Library version 8 or later (an extension is available on request until 1 November 2026). This is a publishing gate, not a runtime kill switch. an already-published version-7 binary keeps transacting, but no new release, including a security patch, can ship on version 7 after the gate. Version 9 shipped in May 2026, and there is no direct version-7-to-9 jump, so migrate to version 8 first. Verify the `com.android.billingclient:billing` dependency is at least version 8 before the deadline, and that an app selling digital goods actually uses Play Billing rather than a side payment flow. Source. [Android Play Billing deprecation FAQ](https://developer.android.com/google/play/billing/deprecation-faq).

### 2.5 Target API level (annual bump, HARD)

New apps and updates must target Android 16 (API 36) or later from 31 August 2026 (Play Console extension to 1 November 2026), existing apps must target API 35 or later to stay visible to new users on newer devices, Wear OS and Automotive OS must target API 35 or later, TV and XR API 34 or later. Android 17 is API 37, released 16 June 2026, and its Play policy changes land 27 January 2027 (Wear OS, Android TV, and Automotive target API 34 or later), effective 31 August 2025 with an extension window. The 2026 bump to API 36 (Android 16) for new apps and updates, reported for 31 August 2026 with a version-35 minimum for existing apps, is consistent with Google's yearly release pattern but should be verified live on the target-sdk page before it is written as a fixed date. Verify `targetSdkVersion` is at least 35 today and plan for at least 36 by the 2026 deadline.

From August 2027 (exact day not published) new and updated apps must target API level 37 (Android 17). That target removes developer opt-outs for orientation and resizability restrictions on large screens. The Android Developers Blog stated this on 18 November 2026. The target API level page, checked 25 November 2026, still states the 31 August 2026 API 36 floor and does not mention API 37 or August 2027.

Sources. [Android target SDK requirement](https://developer.android.com/google/play/requirements/target-sdk), [Play Console target API help](https://support.google.com/googleplay/android-developer/answer/11926878?hl=en), [Adaptive quality standards, 18 November 2026](https://developer.android.com/blog/posts/google-play-adaptive-quality-standards).

### 2.6 Disruptive ads and unexpected full-screen interstitials (HARD)

The Better Ads Experiences policy bans full-screen interstitials that appear unexpectedly (for example when a user is about to read an article or is mid-task), ads at the start of a content segment or before the app's loading screen, and full-screen interstitials that cannot be closed after 15 seconds (opt-in and rewarded ads excepted). Allowed. interstitials at a natural transition point (end of a game level or chapter), non-full-screen ads, and genuine opt-in or rewarded ads. Verify no interstitial fires at app launch or mid-task, every interstitial has a close control that works by 15 seconds, and ads do not overlay system controls or the app's own UI.

Sources. [Play Console ads policy](https://support.google.com/googleplay/android-developer/answer/9857753?hl=en), [Play Better Ads Experiences](https://support.google.com/googleplay/android-developer/answer/12271244?hl=en).

### 2.7 Health Connect and health-apps data policy

A health app completes the Health Apps Declaration (the Health Connect declaration form enforcement began in March 2025). A January 2026 tightening added a medical-device labeling system, stricter Health Connect data justifications, and a ban on using age-restricted signals for health profiling. requesting sensitive Health Connect read permissions requires proving the data is necessary to the app's primary function. Existing health apps migrate to a verified Organization Account by 28 January 2026. an app without regulatory clearance shows the disclaimer that it is not a medical device. Verify the declaration is complete, each Health Connect permission has a core-function justification, the Organization Account is migrated, and the label or disclaimer is correct.

Sources. [Play Console Health content and services](https://support.google.com/googleplay/android-developer/answer/16679511?hl=en), [Play Console Health Connect permissions](https://support.google.com/googleplay/android-developer/answer/12991134?hl=en).

### 2.8 Real-money games and Brazilian betting license (HARD)

- **Google Real-Money Games**: Google Play began onboarding a wider range of real-money gaming (RMG) apps in 2021 in markets with pre-existing licensing frameworks. In January 2024 Google announced that it would support game types and operators not covered by an existing licensing framework, to launch in June 2024 for users in India, Mexico, and Brazil. Play Console Help (effective 4 June 2026) lists no active RMG pilots. The India DFS and Rummy pilot ended on 28 September 2023 and its grace period ended on 22 January 2026; former pilot apps stay on Google Play in India only if they remove real-money functionality. The Mexico DFS pilot concluded on 4 June 2026, and RMG apps in Mexico must be one of the game types Play allows there. Verify a real-money-game app is in a country where Play allows its game type, with an accepted license, the real-money-game declarations, age-gating, geo-restriction, and the correct service-fee model in place.
- **Apple Brazilian Betting License (May 8, 2026)**: Following changes to Brazil's fixed-odds betting regulation, apps with fixed-odds betting (gambling) features can only be distributed on the App Store in Brazil with a valid fixed-odds betting license from the **Secretariat of Prizes and Bets (SPA)**.
  - Answering "Yes" to the gambling question in the age rating questionnaire in App Store Connect will automatically set the app's Brazil age rating to **A18**.
  - To trigger the license verification process, **a new app version must be submitted** for review; simply updating the App Review Information section in App Store Connect alone is insufficient and will not start the verification review.
  - License information must be explicitly provided in the App Review Information section during the submission of the new version.

Sources. [Google real-money games approach](https://android-developers.googleblog.com/2024/01/a-new-approach-to-real-money-games-on-google-play.html), [Play Console Help, real-money gaming pilots](https://support.google.com/googleplay/android-developer/answer/12918670?hl=en), Apple Developer News, "Brazilian betting license requirement for App Store availability" (May 8, 2026).

### 2.9 Media permissions, exact alarm, package visibility, and account-deletion URL

- Photo and Video permissions. only an app with a genuine broad-access need keeps `READ_MEDIA_IMAGES` or `READ_MEDIA_VIDEO`. one-time or limited use uses the Android Photo Picker. full compliance was mandatory from 28 May 2025, and a non-compliant app is subject to removal.
- Account deletion. an app that allows in-app account creation provides both an in-app deletion path and a web-based deletion URL, both declared in the Data safety form. an unreachable deletion URL is a frequent rejection.
- `QUERY_ALL_PACKAGES` (package visibility) and `SCHEDULE_EXACT_ALARM` or `USE_EXACT_ALARM` remain declaration-gated permissions that require a justification against an approved use case.

Sources. [Play Console Photo and Video permissions](https://support.google.com/googleplay/android-developer/answer/14115180?hl=en), [Play Console account deletion](https://support.google.com/googleplay/android-developer/answer/13327111?hl=en).

### 2.10 Adaptive app quality on foldables (April 2027)

Starting April 2027 (exact day not published), an app on Google Play must meet at least Tier 3 (Adaptive ready) of the Android adaptive app quality guidelines for foldables. An app that does not will no longer be able to publish or update, and may have reduced visibility. Existing un-updated apps remain downloadable. Tier 3 means the app fills the available display area without letterboxing or compatibility modes, keeps scroll position, text input, and media playback across rotation, folding and unfolding, and resizing, and supports multi-window. On a large screen (sw >= 600dp), including the 1:1 and 4:3 foldable emulators, the device supports every orientation regardless of `android:screenOrientation`, and multi-window even when `android:resizeableActivity` is false. Remove a fixed orientation and the resize opt-out, and test those two emulators.

Beginning April 2027, a new app or a store-listing update also needs 3 foldable screenshots in addition to the standard 2 phone screenshots. At least one 1:1 unfolded inner display, at least one 4:3 unfolded inner display, and at least one 10:16 portrait folded outer screen. A 16:10 landscape folded screenshot is optional. Phone landscape 16:9 is now optional in addition to portrait 9:16. Upload them in Play Console under Grow, Store presence, Store listings. Screenshots from the foldable 1:1 and 4:3 inner-display emulators are compliant.

Games are on a later quality date. From April 2027 a game needs at least 3 foldable screenshots plus 1 phone screenshot in its primary orientation. From August 2027 a game must meet Tier 3 (Ready) for large screens and foldables to publish a new game or an update. A game may render full screen in its supported orientations and letterbox in-engine when rotated to an unsupported one. The guard therefore does not flag a Unity project for a fixed orientation. The quality framework will later expand to Tier 2 and Tier 1 across foldables, tablets, Googlebooks, and Android XR. No date is published for that expansion.

Sources. [Adaptive quality standards, 18 November 2026](https://developer.android.com/blog/posts/google-play-adaptive-quality-standards), [Games on foldables, 18 November 2026](https://developer.android.com/blog/posts/elevating-game-quality-foldables-large-screens-google-play), [Tier 3 adaptive ready](https://developer.android.com/docs/quality-guidelines/adaptive-app-quality/tier-3).

## 3. Cross-cutting (both platforms)

### 3.1 CSAM reporting for UGC apps (LEGAL)

- US, 18 U.S.C. 2258A. a provider that gains actual knowledge of an apparent child-sexual-abuse violation must report to the NCMEC CyberTipline as soon as reasonably possible. the provider is not required to affirmatively search, but must report on knowledge. The REPORT Act (signed 7 May 2024) raised penalties (first offense 600,000 to 850,000 dollars, pattern up to 1,000,000 dollars, scaling with provider size), expanded reportable conduct to child sex trafficking and enticement, and extended evidence preservation from 90 days to 1 year.
- UK, the Online Safety Act 2023. in-scope user-to-user and search services carry illegal-harm duties including child sexual exploitation and abuse. the first illegal-content Codes took effect 17 March 2025, and the children's-access duties from 25 July 2025. penalty up to 18 million pounds or 10 percent of global revenue.
- EU, the CSA Regulation is not yet a final permanent instrument (the mandatory-scanning push was dropped for voluntary detection, trilogues ongoing). the temporary derogation that permits voluntary scanning was reinstated to run to 2028. Do not hard-code an EU mandatory-scanning duty yet. track it as pending.

Verify, for a US-facing UGC app. a documented escalation path to file a NCMEC report on actual knowledge, a 1-year preservation policy for the reported content, and a reporting mechanism. Sources. [18 U.S.C. 2258A](https://www.law.cornell.edu/uscode/text/18/2258A), [Ofcom illegal harms](https://www.ofcom.org.uk/online-safety/illegal-and-harmful-content/), [Council CSA Regulation position](https://www.consilium.europa.eu/en/press/press-releases/2025/11/26/child-sexual-abuse-council-reaches-position-on-law-protecting-children-from-online-abuse/).

### 3.2 UGC minimum requirements and Child Safety Standards (STORE)

- Apple Guideline 1.2. a UGC or social app has all four. a content filter, an in-app report mechanism with timely responses, the ability to block abusive users, and published developer contact info. Apps must remove reported content and eject the offending user within 24 hours of a report. a 6 February 2026 update states that random or anonymous chat apps are explicitly subject to 1.2.
- Google Play UGC policy. an app with UGC requires terms acceptance before posting, defines and prohibits objectionable content, provides an in-app system to report and block objectionable content and users, and acts on reports.
- Google Play Child Safety Standards, effective 19 March 2025 for the Social and Dating categories. five requirements. published CSAE standards on a globally reachable web page that names the app and developer with the link entered in Play Console, an in-app feedback mechanism, a CSAM response protocol, a named child-safety point of contact, and compliance with in-jurisdiction child-safety law. this applies regardless of whether the app actually has child users, and is a removal cause for the Social and Dating categories.

Sources. [Apple App Review Guidelines](https://developer.apple.com/app-store/review/guidelines/), [Google Play Child Safety Standards](https://support.google.com/googleplay/android-developer/answer/14747720?hl=en).

### 3.3 Accessibility as a store-review dimension

Neither store hard-rejects for failing WCAG, so this is a medium store risk and a high legal risk (see 3.6 and the European Accessibility Act in the EU doc).

- Apple Accessibility Nutrition Labels, introduced 2025, appear on the product page and cover 9 features (VoiceOver, Voice Control, Larger Text, Dark Interface, Differentiate Without Color Alone, Sufficient Contrast, Reduced Motion, Captions, Audio Descriptions). they are voluntary now, and Apple states they will become required to submit over time. a claimed feature must let users complete all common tasks with it. Whether App Review acts on a misleading label under Guideline 2.3 (accurate metadata) is unverified, see [ACCESSIBILITY.md](ACCESSIBILITY.md) section 11.
- Google Play provides tooling, not a gate. the Accessibility Scanner and TalkBack. checkable criteria include touch targets of at least 48dp, content descriptions on all interactive and graphical elements, and TalkBack-navigable controls.

Verify. Apple Accessibility Nutrition Labels populated and not over-claimed, UIAccessibility labels and traits present, and on Android the 48dp targets, content descriptions, and a clean Accessibility Scanner run. Sources. [Apple Accessibility Nutrition Labels](https://developer.apple.com/help/app-store-connect/manage-app-accessibility/overview-of-accessibility-nutrition-labels/), [Android accessibility testing](https://developer.android.com/guide/topics/ui/accessibility/testing).

### 3.4 Account and data deletion, the web URL (STORE, commonly missed)

- Apple Guideline 5.1.1(v). an account-creating app lets users start account and associated-data deletion in-app (in force since 30 June 2022). a public web deletion or privacy-choices page is provided through the optional Privacy Choices URL in App Store Connect.
- Google Play. an account-creating app provides both an in-app deletion path and a web-link resource for account and data deletion that works even after uninstall, both declared in the Data safety form. an invalid or unreachable deletion URL is a frequent rejection.

Verify the in-app delete flow deletes data (not deactivate), and that a publicly reachable web deletion URL (returns 200, no login wall) is declared. Sources. [Apple offering account deletion](https://developer.apple.com/support/offering-account-deletion-in-your-app/), [Google Play account deletion](https://support.google.com/googleplay/android-developer/answer/13327111?hl=en).

### 3.5 OFAC sanctions and embargoed-territory availability (LEGAL)

US sanctions prohibit providing goods or services to blocked persons and embargoed territories. Apple itself settled with OFAC for 466,912 dollars in 2019 for hosting a blocked developer's apps, and 2025 reporting found sanctioned-linked apps slipping into both stores, so the developer's own compliance still matters. Verify the developer or entity is not on the OFAC SDN list, and the app's country availability in App Store Connect and Play Console excludes the embargoed territories (Cuba, Iran, North Korea, and the sanctioned regions of Ukraine). Source. [TTP on sanctioned apps in the stores](https://www.techtransparencyproject.org/articles/u.s.-sanctioned-firms-find-opening-in-apple-and-google-app-stores).

Syria is no longer a comprehensively embargoed territory, but it is not unrestricted either. The OFAC Syria sanctions program ended on 1 July 2025 under Executive Order 14312, OFAC then removed the Syrian Sanctions Regulations (31 CFR Part 542), and the State Department rescinded the state sponsor of terrorism designation effective 24 August 2026. Two controls remain. First, 15 CFR 746.9 still requires a Commerce license to export or reexport to Syria any item subject to the EAR, apart from EAR99 food and medicine, with listed license exceptions that include SPP for qualifying EAR99 items and CCD for qualifying consumer communications software. So before making an app available in Syria, document whether it is subject to the EAR, its classification, and the exception or license relied on. Published software can fall outside the EAR under 15 CFR 734.3(b)(3) and 734.7, but encryption needs its own analysis, and being in an app store does not by itself make an app published. Second, the list-based Assad accountability sanctions (31 CFR Part 569) still block designated persons and any entity they own 50 percent or more of, named or not, so screen counterparties and ownership, not only the developer's own name. Whether Apple or Google serve a Syria storefront is their own decision and separate from US law. Sources. [Executive Order 14312](https://www.govinfo.gov/content/pkg/DCPD-202500725/html/DCPD-202500725.htm), [15 CFR 746.9](https://www.ecfr.gov/current/title-15/subtitle-B/chapter-VII/subchapter-C/part-746/section-746.9), [15 CFR 734.7](https://www.ecfr.gov/current/title-15/subtitle-B/chapter-VII/subchapter-C/part-734/section-734.7), [31 CFR 569.406](https://www.ecfr.gov/current/title-31/subtitle-B/chapter-V/part-569/section-569.406), [OFAC FAQ 1220](https://ofac.treasury.gov/faqs/1220), [SST rescission, Federal Register 2026-17653](https://www.govinfo.gov/content/pkg/FR-2026-08-31/html/2026-17653.htm).

### 3.6 ADA Title III accessibility litigation (LEGAL, US)

Federal Title III web-accessibility suits rose about 27 percent in 2025, and mobile-app suits are a growing share, with WCAG 2.1 AA as the de facto court standard, though there is no DOJ Title III technical rule for private businesses. the DOJ Title II rule requires state and local government apps to meet WCAG 2.1 AA. an interim final rule (FR Doc. 2026-07663, effective 20 April 2026) moved the dates to 26 April 2027 for populations of 50,000 or more and 26 April 2028 for smaller entities, see [ACCESSIBILITY.md](ACCESSIBILITY.md) section 6. Flag WCAG 2.1 AA as a legal risk-mitigation item for US consumer apps, and a hard deadline for government or public-entity apps. Source. [ABA on Title III digital accessibility](https://businesslawtoday.org/2025/08/digital-accessibility-under-title-iii-of-the-ada/).

### 3.7 PSD2 SCA and PCI DSS for card payments outside store billing (LEGAL and contractual)

These apply only to legitimate non-store card payments for real-world goods and services. digital goods and subscriptions must still route through Apple in-app purchase or Google Play Billing.

- PSD2 Strong Customer Authentication. an EU or UK remote card payment for real goods needs two of three factors (knowledge, possession, inherence), usually 3D Secure, with limited exemptions (low value, transaction-risk analysis). PSD3 is expected around 2026 to 2027, so monitor.
- PCI DSS version 4.0.1 is the current standard, with all future-dated requirements mandatory from 31 March 2025. tokenization or Apple Pay or Google Pay keeps the app off the card number and reduces scope to roughly SAQ A. handling raw card data pulls in far heavier requirements.

Verify. if the app takes EU or UK card payments for real goods, SCA and 3D Secure are implemented. if the app handles cards, no card number is stored, logged, or cached, entry goes to a tokenizing processor or a wallet, and the correct SAQ is identified. Sources. [Stripe SCA guide](https://stripe.com/guides/strong-customer-authentication), [PCI SSC SAQ bulletin for v4.0.1](https://www.pcisecuritystandards.org/wp-content/uploads/2024/10/SAQs_for_PCI_DSS_v4.0.1_Bulletin.pdf).

## 4. Consolidated audit checklist (HARD gates)

| Gate | Verify | Platform |
|---|---|---|
| macOS notarization | Developer ID signed, hardened runtime, notarytool submitted, stapled | Apple (non-store macOS) |
| 4.2 / 4.3 | Not a thin wrapper, not a duplicate or clone, not an un-differentiated saturated-category app | Apple |
| Reader app entitlement | 3.1.3(a) conditions and link rules met, no IAP while used | Apple |
| France encryption | French ANSSI declaration uploaded if non-exempt crypto and distributed in France | Apple |
| Content rights | ASC third-party-content question answered, proof available | Apple |
| visionOS App Motion | Declared, Developer Capture screenshots | Apple |
| SDK 26 (all platforms) | Built with Xcode 26 and the platform-26 SDK by 28 April 2026 | Apple |
| SDK 27 (all platforms except macOS) | Built with the platform-27 SDK from April 2027, exact day not yet published | Apple |
| Developer verification | Verified since 30 September 2026 for Brazil, Indonesia, Singapore, and Thailand. Global rollout begins January 2027 (month only, tracked as 1 January) | Android |
| Foreground service types | Manifest type + matching permission + Play Console declaration with demo video | Android |
| Play Integrity | No SafetyNet Attestation, verdict verified server-side | Android |
| Play Billing v8+ | Billing Library at least version 8 before 31 Aug 2026 | Android |
| Target API | targetSdkVersion at least 35 now, plan for 36 by Aug 2026 | Android |
| Disruptive ads | No launch or mid-task interstitial, closable by 15 seconds | Android |
| Health Connect | Declaration, core-function justification, org account, correct label | Android |
| UGC controls | Report, block, filter, published contact, 24-hour remove-and-eject (Apple 1.2) | Both |
| Child Safety Standards | Published CSAE URL, in-app report, response protocol, named contact (Social and Dating) | Google Play |
| CSAM reporting | NCMEC CyberTipline path and 1-year preservation for a US UGC app | Legal |
| Account and data deletion | In-app deletion plus a reachable web deletion URL, declared | Both |
| Sanctions | Entity and owners not SDN-listed, availability excludes embargoed territories, export-control review before a Syria release | Legal |
| Card payments | SCA and 3D Secure on EU or UK real-goods card flows, no PAN stored, correct PCI SAQ | Legal |
| Accessibility labels | Apple Accessibility Nutrition Labels populated and not over-claimed | Apple |

## 5. Sources and verification note

Apple facts cite developer.apple.com. Android and Google Play facts cite developer.android.com and the Play Console help. legal facts cite the statute, the regulator, or the standards body. Where a government or Apple page rendered as a client-side app that resisted an automated read, the fact was cross-checked across reputable sources and is flagged here.

### Source Trust Hierarchy

All sources used for establishing regulatory requirements must adhere to the following priority guidelines:

- Priority 1 (Primary Official): European Commission, EUR-Lex, Official Journal of the European Union, ENISA, EDPB, FTC, NIST, CISA, ICO, and official government publications.
- Priority 2 (Highly Reputable News): Reuters, AP (Associated Press), Bloomberg.
- Priority 3 (Academic): Academic papers and peer-reviewed journals.
- Priority 4 (Industry): Industry blogs and vendor publications.
- Priority 5 (Social & Unverified): LinkedIn, Reddit, Twitter, and AI generated summaries.

### Compliance Pull Request Rules

- Never trust secondary sources before official sources.
- Never create compliance pull requests using Priority 4 or Priority 5 sources unless verified by a Priority 1 source. Any citation or claim sourced from Priority 4 or 5 must be traceably corroborated by an official publication from Priority 1.

Marked unverified, confirm against the primary source before relying on a figure. the 2026 Android target API 36 date (widely reported, consistent with the annual release pattern, but the official target-sdk page still showed the 2025 text at fetch time). the exact `codesign`, `notarytool`, and `stapler` command strings (corroborated across sources, not copied from a rendered Apple page). the exact visionOS, watchOS, and tvOS per-device screenshot pixel dimensions (pull live from the App Store Connect screenshot page). the exact date Apple's Accessibility Nutrition Labels become mandatory (Apple says over time, no date published). the Google real-money-games India final rollout status. the EU CSA Regulation final form (in trilogue). the US BIS annual self-classification report specifics. and the PSD3 timing.

Treat this document as HARD on the existence and direction of each obligation, and advisory on any specific number, version, or date until re-verified against the cited source.
