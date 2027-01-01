---
title: App Store and Google Play rejection playbook
description: How to avoid common App Store and Google Play rejections. Rejection maps, a pre-submission checklist, privacy manifest and Data safety checks, app regulation deadlines, and a guard that runs before you submit.
---

# App Store and Google Play rejection playbook

**The short answer.** Many rejections trace back to a few documented causes. A demo account that does not work, a privacy declaration that does not match what the app and its SDKs really collect, missing in-app account deletion, digital goods sold outside in-app purchase, and an incomplete or placeholder build. This playbook maps documented rejection patterns to the rule behind each one and the fix, and ships a guard that flags selected risks in your project before you submit.

- **149 rejection patterns** with the guideline, how to detect it in your code, and the fix.
- **122 tracked deadlines** across 35 jurisdictions and platform scopes, including the EU AI Act, the Digital Services Act, COPPA and US state age laws.
- **A pre-submission guard** that runs locally or inside AI coding tools like Claude Code, Codex and Cursor.
- **A check of the built file.** `scripts/artifact-audit.py` reads the IPA, APK or app bundle you are about to upload, including what libraries and the build added.
- **An honest split** between what the scan proves and what only a person can check, in [What the scan proves](WHAT-THE-SCAN-PROVES.md). A clean scan is not an approval.
- Free to read. Source on [GitHub](https://github.com/mjmirza/app-store-compliance).

## Start here

| You are | Read this |
|---|---|
| About to submit | [Pre-submission checklist](PRE-SUBMISSION-CHECKLIST.md) |
| Proving deletion, restore and sign in on a running app | [Runtime proof flows](RUNTIME-PROOF.md) |
| Rejected on the App Store | [Apple rejection map](APPLE.md) |
| Rejected on Google Play | [Google Play rejection map](GOOGLE-PLAY.md) |
| Want to appeal | [Root causes and the appeal playbook](MISTAKE-PATTERNS.md) |
| Building a specific kind of app | [Rejection map by app type](BY-APP-TYPE.md) |
| Using Expo, React Native or Flutter | [Cross-platform frameworks](CROSS-PLATFORM-FRAMEWORKS.md) |

## Laws and deadlines

- [Accessibility for App Store and Google Play apps](ACCESSIBILITY.md). Nutrition Labels, TalkBack and VoiceOver, ADA Title II, the static scan.
- [EU rules for apps in 2026](EU-REGULATORY-2026.md). EU AI Act, Digital Services Act trader status, European Accessibility Act, DMA.
- [USA and worldwide rules](GLOBAL-REGULATORY-2026.md). COPPA, state app store accountability acts, UK, Australia, Brazil and more.
- [Regulatory timeline](REGULATORY-TIMELINE.md) and [ruling register](RULING-REGISTER.md).
- [Rule changes by date](PATTERN-CHANGES.md).
- [Platform mechanics](PLATFORM-MECHANICS-2026.md). Notarization, Android developer verification, target API level, Play Billing.

## Privacy, security and payments

- [Mobile privacy guide](MOBILE-PRIVACY-MONITOR-2026.md). Privacy manifests, App Tracking Transparency, Google Data safety.
- [Mobile security requirements](MOBILE-SECURITY-2026.md).
- [Loot boxes and gambling by country](GAMBLING-MATRIX.md).
- [Other app stores](OTHER-STORES.md).

## Frequently asked questions

**Why was my app rejected under Apple guideline 2.1?** The reviewer could not fully use the app. Usually a broken demo account, a backend that was down, placeholder content or an in-app purchase that did not load.

**Do I need a privacy manifest?** Yes, for iOS apps that call required-reason APIs. SDKs on Apple's list of commonly used SDKs must ship their own manifest, and signatures when used as binary dependencies. A missing API declaration triggers ITMS-91053 on upload.

**Do I need in-app account deletion?** Yes. Apple requires deletion to start inside the app. Google requires an in-app path plus a web page where users can request deletion.

**Can I use Stripe instead of in-app purchase?** For physical goods and real-world services, yes. For digital goods it depends on the storefront. In-app purchase is the default, the EU allows alternative payment processing, and US link-out rules loosened in 2025.

**How many testers does a new Google Play account need?** Personal accounts created after 13 November 2023 need a closed test with at least 12 testers opted in for 14 days in a row before they can apply for production access.

**Does the EU AI Act affect my app?** Possibly. Article 50 transparency duties apply from 2 August 2026, and which ones bind you depends on whether you are a provider or a deployer.

Questions from the X replies are answered in the [FAQ](FAQ.md). More answers in the [full question index](questions.md) and the [Q&A discussions](https://github.com/mjmirza/app-store-compliance/discussions/categories/q-a).

## Run the guard

```bash
git clone https://github.com/mjmirza/app-store-compliance ~/repositories/app-store-compliance
bash ~/repositories/app-store-compliance/scripts/install.sh install
```

Maintained by [Mirza Iqbal](https://github.com/mjmirza). Not affiliated with Apple or Google. App Store is a trademark of Apple Inc. Google Play is a trademark of Google LLC.

<script type="application/ld+json">
{"@context":"https://schema.org","@type":"SoftwareSourceCode","name":"App Store Compliance Playbook","description":"Open playbook and pre-submission guard to stop App Store and Google Play rejections.","codeRepository":"https://github.com/mjmirza/app-store-compliance","programmingLanguage":["Shell","Python"],"author":{"@type":"Person","name":"Mirza Iqbal","url":"https://github.com/mjmirza","sameAs":["https://twitter.com/MirzaJhanzaib","https://next8n.com"]},"keywords":"App Store rejection, Google Play rejection, app review guidelines, privacy manifest, Data safety, account deletion, EU AI Act, COPPA"}
</script>
