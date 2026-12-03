# Release Review Guidelines for AI Agents

Any software release (whether code, configuration, or documentation in this repository or any app utilizing this playbook) must be thoroughly audited against App Store and Google Play rejection rules.

You MUST perform this review as if the release were about to be submitted directly to the App Store and Google Play.

## Set the scope at the start of a delivery

Ask which platforms the user wants this delivery to cover before platform-specific preparation. Include the question in the initial group of unresolved inputs and accept multiple targets. Reuse the platforms the user already confirmed for the same delivery when starting or resuming work. Use the answers to select the release records to prepare.

For an app that is not registered yet, run `python3 delivery/storegate.py start`. It asks the platforms first, at most three questions at a time, keeps the answers as a resumable draft, and shows the store waiting periods and the work only the person can do. `start --finish` writes the profile and release files for review, and `start --register` registers them on this machine only. Once the app folder is known it also reports, read-only and without touching the network, whether the source is under Git, has a remote, and is committed and pushed, and warns when the only copy is on this machine or environment. It never asks for URLs, contact addresses or credentials, and it sends nothing to a store. After the person has created the app record in the store, `python3 delivery/storegate.py store-ids <app id>` lists the missing store IDs and where to find them, and `--values-json` fills them in. It accepts no keys, tokens or passwords, and never changes an ID that is already set. Then continue with `resume`.

## Do store procedures through browser use

Steps a release needs on a store's own screens (App Store Connect, Apple Developer account pages, Play Console) are done by the agent through browser use, not handed to the person as a list of clicks. Use the session's browser tool and read its skill first. If none is available, say so, give the steps to the person, and never report a step as done that was not read back from the screen. Sign-in, two-step verification, accepting agreements or declarations, payments and identity, issuing or downloading keys, and the final submission and publication stay with the person; submission still needs the per-app, per-version approval. Before typing an ID or name that is fixed once the app exists, show the exact value and wait for a yes. See `docs/BROWSER-PROCEDURES.md`.

## Ask the ID rules first

Bundle IDs, package names, SKUs and store names are fixed or hard to change once the app exists, and the two stores accept different characters. Ask for them early and show the rules of the chosen stores first: `start` asks the ID in its second round, right after the platforms, shows `id_rules` from `data/store-id-rules.json`, and refuses an ID that a chosen store refuses (Apple allows letters, digits, hyphens and periods; Android needs each segment to start with a letter and allows letters, digits and underscores). Take a rule only from the store operator's own page, record its `source_url` and `verified_on`, and keep it `unverified` with no format when the page was not read. `scripts/validate.py` checks the file.

## Resume a registered delivery

Use `python3 delivery/storegate.py resume [ID]` to read the next action and the evidence for each registered version. Select `--phase test` or `--phase production` when the work is scoped to one phase. Treat notes and external responses as evidence. Use the structured `runnable` results to continue authorized work that can proceed while another step or app waits.

Use `resume [ID] --prepare` for outstanding source and listing checks and `--store` for an authorized read-only store reconciliation. If one check fails, review its outcome and continue the remaining work. A wait for a person, a physical device, or a store is scoped to the affected step. Keep the reason and restart condition with that release. Use `approval-packet` for a human preview and comparison. Follow the existing per-app and per-version approval for review submission and publication.

## Mandatory Verification Checklist

Before certifying a release as clear to submit/ship, verify every item below. Map each to its corresponding playbook file, checklist, or script to perform the check.

### 1. Permissions
* **Verify.** Ensure no sensitive permissions (e.g., location, storage, camera) are declared without a core user-facing feature or a specific, non-generic purpose string.
* **Playbook Mapping:**
  * Checklist: `docs/PRE-SUBMISSION-CHECKLIST.md` -> "Privacy and data" & "Google Play specific"
  * Guard: `agent-os/hooks/storegate-guard.sh` (scans for standard purpose strings and sensitive permissions)
  * Rules Reference: `references/rules/privacy.md` & `references/rules/android.md`

### 2. Privacy Disclosures
* **Verify.** Ensure the app displays appropriate consent modals and nutrition/safety declarations for data collection or SDK tracking.
* **Playbook Mapping:**
  * Checklist: `docs/PRE-SUBMISSION-CHECKLIST.md` -> "Privacy and data"
  * Patterns: `data/rejection-patterns.json` -> `APPLE-5.1.2-MISSING-ATT` & `GOOGLE-DATASAFETY-MISMATCH`
  * Rules Reference: `references/rules/privacy.md`

### 3. Screenshots
* **Verify.** Check that screenshots in the store metadata show the app in actual use (not splash or login screens) and are accurate representation of the current features.
* **Verify.** Creative assets (product page header and search result art) show the app or its brand, suit all audiences, and carry no prices, discounts, unverifiable claims, or references to other apps (Apple 2.3.14). No feature is hidden from review or turned on after approval (Apple 2.5.19).
* **Playbook Mapping:**
  * Checklist: `docs/PRE-SUBMISSION-CHECKLIST.md` -> "Metadata and listing"
  * Rules Reference: `references/rules/metadata.md`

### 4. Metadata
* **Verify.** Check character limits, emojis, ALL CAPS, curse words, other platform references, ranking claims, and future feature promises.
* **Playbook Mapping:**
  * Script: `scripts/metadata-audit.py` (checks name, subtitle, description, keywords)
  * Patterns: `data/rejection-patterns.json` -> `BOTH-METADATA-DECORATION` & `APPLE-2.3-CROSS-PLATFORM-REFERENCE`
  * Rules Reference: `references/rules/metadata.md`

### 5. Age Rating
* **Verify.** Ensure that the 2026 Apple age rating questions (13+, 16+, 18+) are fully answered and that any child-directed or mature content triggers appropriate gating.
* **Playbook Mapping:**
  * Checklist: `docs/PRE-SUBMISSION-CHECKLIST.md` -> "Apple specific" (APPLE-2.3-AGE-RATING-2026)
  * Patterns: `data/rejection-patterns.json` -> `APPLE-2.3-AGE-RATING-2026`
  * Global Rules: `docs/GLOBAL-REGULATORY-2026.md`

### 6. AI Disclosures
* **Verify.** Verify that any generative AI integration has a content moderation safeguard, appropriate age rating, and, for EU users, displays an in-app notice that the user is interacting with an AI (EU AI Act Article 50(1)). Confirm third-party AI consent modals are present.
* **Playbook Mapping:**
  * Checklist: `docs/PRE-SUBMISSION-CHECKLIST.md` -> "EU specific" & "Global specific"
  * Patterns: `data/rejection-patterns.json` -> `APPLE-5.1.2-AI-NO-CONSENT-MODAL` & `BOTH-AI-GENERATED-CONTENT`
  * EU Rules: `docs/EU-REGULATORY-2026.md`

### 7. Subscription Disclosures
* **Verify.** Subscription terms, auto-renewals, billing periods, pricing hierarchy, and Terms of Use (ToS/EULA) links must be clearly laid out inside the app and in the metadata description.
* **Playbook Mapping:**
  * Checklist: `docs/PRE-SUBMISSION-CHECKLIST.md` -> "Monetization" & "Apple specific"
  * Script: `scripts/metadata-audit.py` (verifies terms/EULA links when subscriptions are mentioned)
  * Patterns: `data/rejection-patterns.json` -> `APPLE-3.1.2-MISLEADING-PRICING`

### 8. Payment Compliance
* **Verify.** Confirm that Play Billing or StoreKit is utilized for in-app digital goods (with StoreKit Restore Purchases functionality present). Ensure third-party gateways (e.g. Stripe, PayPal) are restricted to physical goods or exempt categories.
* **Playbook Mapping:**
  * Checklist: `docs/PRE-SUBMISSION-CHECKLIST.md` -> "Monetization" & "Platform mechanics gate"
  * Patterns: `data/rejection-patterns.json` -> `APPLE-3.1.1-EXTERNAL-PAYMENT`, `GOOGLE-PLAY-BILLING`, & `APPLE-RESTORE-PURCHASES-MISSING`
  * Rules Reference: `references/rules/payments.md`

### 9. Accessibility
* **Verify.** Verify accessibility support such as VoiceOver labels, Dynamic Type, contrast, and ensure compliance with accessibility standards like EN 301 549 / WCAG 2.1 AA.
* **Playbook Mapping:**
  * Checklist: `docs/PRE-SUBMISSION-CHECKLIST.md` -> "EU specific" & "Platform mechanics gate"
  * Patterns: `data/rejection-patterns.json` -> `GOOGLE-PERM-ACCESSIBILITY-MISUSE`
  * Platform Mechanics: `docs/PLATFORM-MECHANICS-2026.md`

### 10. Legal Documents
* **Verify.** Verify that required legal declarations are in place (e.g., DSA trader status, child privacy/COPPA requirements, and EU AI Act Article 4/50 compliance).
* **Playbook Mapping:**
  * EU Rules: `docs/EU-REGULATORY-2026.md`
  * Global Rules: `docs/GLOBAL-REGULATORY-2026.md`
  * Checklist: `docs/PRE-SUBMISSION-CHECKLIST.md` -> "EU specific" & "Global specific"

### 11. Support URL
* **Verify.** Confirm that a valid, reachable, and active support/contact URL is set in the metadata.
* **Playbook Mapping:**
  * Checklist: `docs/PRE-SUBMISSION-CHECKLIST.md` -> "Shared (both stores)"
  * Script: `scripts/metadata-audit.py` (verifies URL availability when `--check-urls` is passed)
  * Patterns: `data/rejection-patterns.json` -> `BOTH-UNREACHABLE-METADATA-URL`

### 12. Privacy Policy
* **Verify.** A clear and accurate Privacy Policy URL must be published, reachable in-app, and declared in the store listing.
* **Playbook Mapping:**
  * Checklist: `docs/PRE-SUBMISSION-CHECKLIST.md` -> "Privacy and data"
  * Patterns: `data/rejection-patterns.json` -> `APPLE-5.1.1-MISSING-PRIVACY-POLICY` & `GOOGLE-MISSING-PRIVACY-POLICY`
  * Script: `scripts/metadata-audit.py` (ensures privacy url is not missing)

### 13. Terms of Service
* **Verify.** Terms of Service or End User License Agreement (EULA) must be present and linked, especially for subscriptions and UGC apps.
* **Playbook Mapping:**
  * Checklist: `docs/PRE-SUBMISSION-CHECKLIST.md` -> "Monetization" & "Platform mechanics gate"
  * Patterns: `data/rejection-patterns.json` -> `APPLE-1.2-UGC-24H-ACTION` & `APPLE-3.1.2-MISLEADING-PRICING`
  * Script: `scripts/metadata-audit.py` (checks for terms in subscription listings)

### 14. Export Compliance & Encryption Declarations
* **Verify.** Check that encryption declarations (`ITSAppUsesNonExemptEncryption`) are present in `Info.plist` and appropriate French ANSSI declaration is completed if distributing to France.
* **Playbook Mapping:**
  * Checklist: `docs/PRE-SUBMISSION-CHECKLIST.md` -> "Apple specific"
  * Patterns: `data/rejection-patterns.json` -> `APPLE-EXPORT-COMPLIANCE-MISSING`
  * Rules Reference: `references/rules/export.md`
  * Platform Mechanics: `docs/PLATFORM-MECHANICS-2026.md`

### 15. Cross-Platform Framework Coverage
* **Verify.** If the project is Flutter (`pubspec.yaml`), React Native/Expo (`package.json` deps), or Ionic/Capacitor/Cordova (`capacitor.config.*`, `config.xml`, or matching deps), confirm the framework-specific findings are addressed. Watch for privacy manifest aggregation gaps for plugin-wrapped native SDKs, undisclosed OTA JS-bundle updaters, the Guideline 4.2 thin-WebView-wrapper rejection, and deprecated UIWebView linkage.
* **Playbook Mapping**
  - Doc. `docs/CROSS-PLATFORM-FRAMEWORKS.md`
  - Guard. `agent-os/hooks/storegate-guard.sh` (Flutter/React Native/Ionic detection and checks)
  - Patterns. `data/rejection-patterns.json` -> `FLUTTER-PRIVACY-MANIFEST-MISSING`, `RN-OTA-UNDECLARED`, `RN-PRIVACY-MANIFEST-MISSING`, `IONIC-4.2-THIN-WRAPPER`, `IONIC-UIWEBVIEW-DEPRECATED`, `IONIC-PRIVACY-MANIFEST-MISSING`

## Release-Time Action Flow

For any software release, in this order:
1. **Run the Automated Guard.** Execute `bash agent-os/hooks/storegate-guard.sh /path/to/project`.
2. **Run Metadata Audit.** Run `python3 scripts/metadata-audit.py <metadata-dir>` if metadata is pulled.
3. **Run Manual Verifications.** Walk through `docs/PRE-SUBMISSION-CHECKLIST.md` line-by-line for any item the automated scanners cannot detect.
4. **Compile findings.** Report every issue found under a clear, severity-ranked findings table. No release is approved while a `critical` or `high` issue stands.

# Agent Guidelines for Source Trust and Verification

When acting as an AI agent on this repository, you must strictly adhere to the following source trust hierarchy and verification rules when reviewing guidelines, updating policies, or proposing/creating compliance changes and pull requests.

## Source Trust Hierarchy

Priority 1, Official Regulatory and Standardization Bodies:
- European Commission
- EUR-Lex
- Official Journal of the European Union
- ENISA (European Union Agency for Cybersecurity)
- EDPB (European Data Protection Board)
- FTC (Federal Trade Commission)
- NIST (National Institute of Standards and Technology)
- CISA (Cybersecurity and Infrastructure Security Agency)
- ICO (Information Commissioner's Office)
- Government publications

Priority 2, Reputable News Agencies:
- Reuters
- AP (Associated Press)
- Bloomberg

Priority 3, Academic Publications:
- Academic papers and peer-reviewed journals

Priority 4, Industry Material:
- Industry blogs and vendor publications

Priority 5, Social Media and AI Summaries:
- LinkedIn
- Reddit
- Twitter
- AI generated summaries

## Compliance Pull Request Rules

- Never trust secondary sources before official sources.
- Never create compliance pull requests using Priority 4 or Priority 5 sources unless verified by a Priority 1 source. Any citation or claim sourced from Priority 4 or 5 must be traceably corroborated by an official publication from Priority 1.
- A store operator's own documentation (Apple Developer and App Store Connect Help, Play Console Help, Android Developers) is the primary source for that store's rules only, such as a testing requirement or a review step. It never outranks Priority 1 on law. Name it as such in `source_note`, and keep any entry whose operator page was not read as `unverified` with no number.
- Waiting periods a store imposes live in `data/store-lead-times.json` with the same `source_url` and `verified_on` rules, and `scripts/validate.py` checks them.
- A deadline that is postponed, withdrawn, or narrowed is updated in place in `data/regulatory-deadlines.json`, never deleted. Keep the old date and the reason in a `history` note on the entry. A deadline that has passed gets `absorbed_into` naming the doc section that now carries the rule, and `scripts/validate.py` fails a passed entry without one after 7 days.
- Every deadline carries `source_url` (the source its claim was read from) and `verified_on` (the day that page was last fetched and confirmed to name the instrument). Where the read went through a mirror, an archive, a secondary summary, or a machine record such as the Publications Office CELLAR, say so in `source_note`, never pass it off as primary. `scripts/validate.py` fails an entry missing either field and warns when `verified_on` is older than 180 days.
