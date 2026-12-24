# Rules. Payments, in app purchase, subscriptions

12 rules in this category. Generated from data/rejection-patterns.json. Each rule names the guideline, the severity, what triggers it, and the fix.

## APPLE-3.1.1-EXTERNAL-PAYMENT

- Title. Digital goods sold outside in app purchase
- Platform. apple
- Guideline or policy. 3.1.1
- Severity. critical
- Dates. Added 2026-06-06, last changed 2026-06-06
- What triggers it. A web checkout or external payment SDK is used for digital content rather than StoreKit.
- How to fix it. Route all digital goods through StoreKit in app purchase unless the app is a documented exempt category.
- Detection signals. Stripe, PayPal, checkout, WKWebView payment, buy now
- Present means handled. StoreKit, SKProduct, Product.purchase, in app purchase

How to detect.

```bash
grep -rnE 'Stripe([^a-z]|$)|PayPalCheckout|braintree|razorpay' --include='*.swift' --include='pubspec.yaml' --include='package.json' . && ! grep -rnE 'StoreKit|SKProduct|Product.purchase|in_app_purchase|purchases_flutter|flutter_inapp_purchase|react-native-iap|react-native-purchases|expo-iap|cordova-plugin-purchase|@revenuecat/purchases-capacitor' --include='*.swift' --include='pubspec.yaml' --include='package.json' .
```

## APPLE-GAMBLING-BRAZIL-LICENSE

- Title. Missing Brazilian fixed-odds betting license
- Platform. apple
- Guideline or policy. 3.1.1
- Severity. critical
- Dates. Added 2026-07-26, last changed 2026-09-05
- What triggers it. An app that indicates gambling/betting features but does not provide a valid fixed-odds betting license from the Secretariat of Prizes and Bets (SPA) in its App Review Information section when distributing on the Brazil storefront.
- How to fix it. Select 'Yes' to the gambling question in the age rating questionnaire (which automatically sets the Brazil age rating to A18), provide a valid fixed-odds betting license from the Secretariat of Prizes and Bets (SPA) in the App Review Information field, and submit a new app version for verification. A new app version must be submitted to start licence verification, editing App Review Information alone does not (Apple Developer news x4eyetnp, 8 May 2026).
- Detection signals. gambling, fixed-odds betting, Secretariat of Prizes and Bets, SPA license

How to detect.

```bash
grep -rni 'gambling\|fixed-odds\|betting' --include='*.swift' .   # then verify the SPA license is provided in App Review Information for Brazil storefront
```

## GOOGLE-PLAY-BILLING

- Title. Digital goods sold without Play Billing
- Platform. google
- Guideline or policy. Payments
- Severity. critical
- Dates. Added 2026-06-06, last changed 2026-12-24
- What triggers it. A web checkout or third party payment SDK is used for in app digital goods rather than Play Billing.
- How to fix it. Use Play Billing for in app digital goods, with regional alternatives only where Google permits. In South Korea, from 31 December 2026 the published Play fee schedule (Play Console Help answer 16954621) prices an external web link as well as in-app billing. To offer your own billing or a web link there, enroll in the billing choice program (answer 17161464, read on 24 December 2026), keep Google Play Billing as a choice, integrate the billing choice APIs, and report every authorized transaction within 24 hours. See docs/GLOBAL-REGULATORY-2026.md section 3.5.
- Detection signals. Stripe, PayPal, checkout, razorpay
- Present means handled. BillingClient, Play Billing, com.android.billingclient

How to detect.

```bash
grep -rnE 'Stripe([^a-z]|$)|PayPal|razorpay' --include='*.kt' --include='*.java' --include='pubspec.yaml' --include='package.json' . && ! grep -rnE 'BillingClient|com.android.billingclient|in_app_purchase|purchases_flutter|flutter_inapp_purchase|react-native-iap|react-native-purchases|expo-iap|cordova-plugin-purchase|@revenuecat/purchases-capacitor' .
```

## GOOGLE-PLAY-BILLING-V8-REQUIRED

- Title. Play Billing Library below version 8
- Platform. google
- Guideline or policy. Payments
- Severity. critical
- Dates. Added 2026-09-13, last changed 2026-09-13
- What triggers it. A com.android.billingclient:billing dependency with a major version below 8. New apps and updates must use Play Billing Library 8 or later from 31 August 2026 (deprecation ladder), with a Play Console extension available until 1 November 2026. Already published v7 binaries keep transacting until the 2027 all-apps deadline.
- How to fix it. Upgrade to com.android.billingclient:billing 8.x, or request the Play Console extension before 1 November 2026. Reference https://developer.android.com/google/play/billing/deprecation-faq
- Detection signals. com.android.billingclient:billing:7, com.android.billingclient:billing-ktx:7, com.android.billingclient:billing:6

How to detect.

```bash
grep -rnoE 'com\.android\.billingclient:billing(-ktx)?:[0-9]+' --include='*.gradle' --include='*.kts' .   # major must be 8 or higher from 31 Aug 2026
```

## APPLE-3.1.2-MISLEADING-PRICING

- Title. Subscription shows the per month price more prominently than the billed amount
- Platform. apple
- Guideline or policy. 3.1.2
- Severity. high
- Dates. Added 2026-06-06, last changed 2026-06-06
- What triggers it. Manual paywall check. An annual subscription shows a small per month figure large and the actual billed total small.
- How to fix it. Show the actual amount the user will be charged at least as prominently as any per month figure. Source. truongduy2611 misleading_pricing rule.

How to detect.

```bash
python3 scripts/metadata-audit.py ./metadata
```

## APPLE-RESTORE-PURCHASES-MISSING

- Title. Non consumable purchase without a Restore Purchases control
- Platform. apple
- Guideline or policy. 3.1.1
- Severity. high
- Dates. Added 2026-06-06, last changed 2026-06-06
- What triggers it. StoreKit purchases are present but no restore path is found.
- How to fix it. Add a visible Restore Purchases control. It is required for non consumables and non renewing subscriptions.
- Detection signals. SKProduct, Product.purchase, StoreKit
- Present means handled. restorePurchases, restoreCompletedTransactions, AppStore.sync, Restore Purchases

How to detect.

```bash
grep -rn 'SKProduct\|Product.purchase\|StoreKit' --include='*.swift' . && ! grep -rn 'restorePurchases\|restoreCompletedTransactions\|AppStore.sync' --include='*.swift' .
```

## BOTH-LOOTBOX-ODDS

- Title. Random reward mechanic without disclosed odds
- Platform. both
- Guideline or policy. Apple 3.1.1, Google gambling
- Severity. high
- Dates. Added 2026-06-06, last changed 2026-06-06
- What triggers it. Loot box, gacha, or random reward purchase present without odds disclosed before purchase.
- How to fix it. Disclose the odds for every random reward before the user purchases.
- Detection signals. lootbox, loot box, gacha, random reward, mystery box

How to detect.

```bash
grep -rni 'lootbox\|loot box\|gacha\|mystery box\|random reward' .
```

## BOTH-SUBSCRIPTION-HARD-CANCEL

- Title. Subscription cancellation requires a phone call, mail, or in-person visit while sign-up is a single tap
- Platform. both
- Guideline or policy. Apple 3.1.2 subscription terms, US FTC Section 5 / ROSCA, state subscription-cancellation statutes (California, New York, Massachusetts)
- Severity. high
- Dates. Added 2026-07-26, last changed 2026-07-26
- What triggers it. A subscription billed outside Apple in-app purchase or Google Play Billing (a web or account-settings cancellation path) directs the person to call, mail, or visit in person to cancel, instead of a self-service in-app or web cancel action. The federal FTC click-to-cancel rule was vacated in 2025 but California, New York, and Massachusetts have their own negative-option statutes in force, and the FTC retains Section 5 and ROSCA authority regardless.
- How to fix it. Provide a self-service cancellation path (in-app button or account-settings web page) that is at least as easy as sign-up. Never require a phone call, a mailed letter, or an in-person visit to cancel a subscription billed outside the app stores' own billing.
- Detection signals. call us to cancel, call to cancel, cancel your subscription by calling, mail a letter to cancel, write to cancel, cancel in person, visit a store to cancel

How to detect.

```bash
grep -rniE 'subscri(be|ption)|auto.renew|membership' --include='*.swift' --include='*.kt' --include='*.java' --include='*.html' --include='*.md' . 2>/dev/null | grep -iE '(^|[^a-z])call[^a-z].{0,24}cancel|cancel.{0,25}[^a-z]call([^a-z]|$)|mail.{0,25}cancel|(^|[^a-z])write[^a-z].{0,24}cancel|cancel.{0,15}(in.person|by.phone|by.mail)'
```

## BOTH-WITHDRAWAL-BUTTON-MISSING

- Title. Prominent contract withdrawal button or function missing for EU consumer contracts
- Platform. both
- Guideline or policy. Apple Guideline 3.1.2, Directive (EU) 2023/2673 Distance Marketing of Financial Services Directive
- Severity. high
- Dates. Added 2026-08-02, last changed 2026-08-02
- What triggers it. Apps offering digital subscriptions or distance contracts to EU consumers that fail to provide a prominent, easily accessible 'withdrawal button' or 'withdrawal function' on their online user interface to cancel/withdraw within 14 days.
- How to fix it. Add a prominent, dedicated, and easily accessible withdrawal button or function on the user interface, allowing consumers to withdraw from contracts/subscriptions without undue friction.
- Detection signals. withdrawal button, withdrawal function, withdraw from contract, distance contract withdrawal, revoke contract, cancel subscription

How to detect.

```bash
grep -rniE 'withdrawal button|withdrawal function|withdraw from contract|distance contract' . 2>/dev/null
```

## APPLE-3.1.1-EXTERNAL-LINK-REGION-GATING

- Title. External purchase link shown on every storefront
- Platform. apple
- Guideline or policy. 3.1.1 and 3.1.3 external purchase links. US-storefront carve-out only (Apple guideline update 1 May 2025, developer.apple.com/news/?id=9txfddzf)
- Severity. high
- Dates. Added 2026-09-05, last changed 2026-10-17
- What triggers it. An external purchase link, button, or call to action ships to all regions. The no-entitlement carve-out applies to the United States storefront only. The same UI is still a 3.1.1 violation in Japan, Canada, Australia, the UK, and most other storefronts, and App Review evaluates per region. Developers report budgeting two rejection rounds for this in 2026. Since 16 October 2026 the Music Streaming Services Entitlement is folded into the StoreKit External Purchase Link Entitlement bullet of 3.1.1(a), and the link must go to a permitted destination, which can vary by region.
- How to fix it. Gate the external link UI on the current storefront (StoreKit Storefront.current, countryCode) and show it only where you hold the entitlement or the US carve-out applies. Outside the US keep the entitlement path and the disclosure sheet.
- Detection signals. ExternalPurchaseLink, ExternalLink, external-purchase-link, openExternalPurchaseLink
- Present means handled. Storefront, storefront, countryCode

How to detect.

```bash
grep -rqn 'ExternalPurchaseLink\|external-purchase-link\|openExternalPurchaseLink' . && ! grep -rqn 'Storefront\|storefront\|countryCode' .
```

## APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS

- Title. Auto-renewable subscription without a Terms of Use link in the app
- Platform. apple
- Guideline or policy. 3.1.2(c) and Apple Developer Program License Agreement Schedule 2 section 3.8(b)
- Severity. medium
- Dates. Added 2026-11-25, last changed 2026-11-25
- What triggers it. Best-effort, and it leans toward silence. The iOS app (native, Flutter or React Native) sells an auto-renewable subscription and no Terms of Use or EULA evidence appears in its code or strings files. Any plausible terms evidence clears it. A RevenueCatUI paywall clears it too when the same file imports RevenueCatUI, react-native-purchases-ui, purchases_ui_flutter or @revenuecat/purchases-capacitor-ui (an @_exported import of RevenueCatUI covers the whole module), because it shows the terms links set in the RevenueCat dashboard, just as SubscriptionStoreView shows the ones Apple configures. RevenueCat used only to make purchases, with no RevenueCatUI paywall, does not count, and neither does an own PaywallView in a file that does not import RevenueCatUI. That is a whole string literal that is a terms label (Terms, Terms and Privacy, T&C, Subscription Terms, Legal Info, ToS, AGB, or a localized word such as Regulamin, Villkor, Ketentuan, Condiciones or Voorwaarden), a terms word of any case inside a UI label (a Link, Button, Text, Label or href argument, a .text or .title assignment, setTitle, or JSX text, also across lines), where a lowercase word counts in a label of up to four words, a URL whose host or path segment holds terms or legal, whose host is tos, or whose path segment is tou, tos, eula, agb, cgu or cgv, an identifier named for the terms (termsURL, Strings.termsOfUse, Config.eulaURL) passed to a UI, link or URL call, a markdown link to the terms, a string with a terms phrase that the code shows through a UI call or a .text or .title property, or a strings-file value that is a terms label, holds a terms phrase or a markdown terms link, or has a terms word under a key that names the terms. Because any of these clears it, the check can miss an app whose only terms-like text is unrelated, such as a strings-file terms key, a broad path segment, a lone capitalized word or an API path that holds terms or legal. A terms phrase in a print, log or analytics call, a comment, an identifier outside a UI or link call, /terms-of-sale, an image or font file, and a lowercase terms word in a longer sentence such as Your search terms returned nothing do not count, and a subscription API named only in a comment or a string does not trigger the check. Guideline 3.1.2(c) points to Schedule 2 of the Apple Developer Program License Agreement, whose section 3.8(b) says links to the Privacy Policy and the Terms of Use must be accessible within the app.
- How to fix it. Link the Terms of Use, your own or Apple's standard EULA at https://www.apple.com/legal/internet-services/itunes/dev/stdeula/, and the Privacy Policy from inside the app, for example on the subscription screen.
- Detection signals. subscriptionPeriod, .autoRenewable, getSubscriptions(, requestSubscription(
- Present means handled. SubscriptionStoreView, unless storeButton(.hidden, for: .policies), a RevenueCatUI paywall (PaywallView, PaywallFooterView, presentPaywall, presentPaywallIfNeeded or paywallFooter, the Objective-C RCPaywallViewController and RCPaywallFooterViewController, or RevenueCatUI.presentPaywall and the Paywall component on React Native, Flutter and Capacitor) in a file that imports RevenueCatUI, react-native-purchases-ui, purchases_ui_flutter or @revenuecat/purchases-capacitor-ui, or anywhere when one file has @_exported import RevenueCatUI, Terms of Use, Terms of Service, Terms and Conditions, EULA, End User License, stdeula, Nutzungsbedingungen, a URL path segment that holds terms or is tou, tos, eula, legal, agb, cgu, cgv or user-agreement, including a .pdf or .html document, a whole string literal such as Terms, Terms and Privacy, Subscription Terms, License Agreement, Legal Info, ToS or AGB, T&C or T&Cs, a lowercase terms word in a short UI label, such as view terms, read our terms or see legal, a localized terms word such as Regulamin, Warunki, Villkor, Ketentuan, Syarat, Condiciones, Condizioni or Voorwaarden, a URL host that holds terms or legal, or is tos, an identifier named for the terms, such as termsURL or Config.eulaURL, passed to a UI, link or URL call

How to detect.

```bash
grep -rnE 'subscriptionPeriod|\.autoRenewable|getSubscriptions\(|requestSubscription\(' . && ! grep -rniE --include='*.swift' --include='*.dart' --include='*.ts' --include='*.tsx' --include='*.js' --include='*.jsx' --include='*.html' --include='*.strings' --include='*.xcstrings' --include='*.arb' --include='strings.xml' --include='*.json' '["`>/.][^"`<]*(terms|legal|eula|tos|tou|agb|t ?& ?cs?|stdeula|end.user licen|nutzungsbedingungen|regulamin|warunki|villkor|ketentuan|syarat|conditions|condiciones|condizioni|termini|voorwaarden|利用規約|条款|이용약관)' . && ! grep -rnE --include='*.swift' --include='*.dart' --include='*.ts' --include='*.tsx' --include='*.js' --include='*.jsx' --include='*.html' --include='*.strings' --include='*.xcstrings' --include='*.arb' --include='strings.xml' --include='*.json' '(Link|Button|Text|Label|open|openURL|openUrl|launchUrl|URL|parse)\([^)]*(terms|Terms|tos|Tos|eula|Eula|legal|Legal|agb)' . && ! grep -rnE --include='*.swift' 'SubscriptionStoreView' . && ! grep -rnE --include='*.swift' --include='*.m' --include='*.dart' --include='*.ts' --include='*.tsx' --include='*.js' --include='*.jsx' 'import RevenueCatUI|react-native-purchases-ui|purchases_ui_flutter|@revenuecat/purchases-capacitor-ui' .   # Schedule 2 section 3.8(b). Best-effort and leans toward silence, any terms-like label, URL, identifier or localized word clears it. The guard also drops comments and log calls, caps a lowercase label at four words, and ignores SubscriptionStoreView when storeButton hides .policies. A RevenueCatUI paywall (PaywallView, presentPaywallIfNeeded, paywallFooter, the Objective-C RCPaywallViewController, or the React Native, Flutter and Capacitor RevenueCatUI.presentPaywall) counts as terms evidence only in a file that imports RevenueCatUI, react-native-purchases-ui, purchases_ui_flutter or @revenuecat/purchases-capacitor-ui, or anywhere after an @_exported import of RevenueCatUI, because it shows the terms links set in the RevenueCat dashboard
```

## ANDROID-RESTORE-CREDENTIALS-REQUIRED

- Title. Sign-in state not restored on a new device
- Platform. google
- Guideline or policy. Play Console technical quality requirements, Zero-Tap Sign-In (Play Console Help answer 17492799)
- Severity. medium
- Dates. Added 2026-09-05, last changed 2026-09-05
- What triggers it. From April 2027 any app with user sign-in, optional or mandatory, must restore the sign-in state when the user moves to a new Android device using the Restore Credentials API. Games are currently out of scope. An app with a login flow and no RestoreCredential integration will miss the requirement.
- How to fix it. Create a restore credential on successful sign-in through Credential Manager, restore it on first launch after device transfer, and clear it on sign-out.
- Detection signals. signInWith, CredentialManager, FirebaseAuth, LoginActivity
- Present means handled. RestoreCredential, createRestoreCredential

How to detect.

```bash
grep -rqn 'signInWith\|CredentialManager\|FirebaseAuth\|LoginActivity' --include='*.kt' --include='*.java' --include='*.xml' --include='*.gradle' --include='*.kts' . && ! grep -rqn 'RestoreCredential' --include='*.kt' --include='*.java' --include='*.xml' --include='*.gradle' --include='*.kts' .
```
