---
name: app-store-compliance
license: LicenseRef-OpenRoots-ORA-2.3
description: Run an enterprise pre submission compliance audit on a mobile app project before uploading to the Apple App Store or Google Play. Use when the user is about to submit, ship, or release an iOS or Android app, when an app was rejected and needs a fix plan, when reviewing App Store Review Guidelines or Google Play policy compliance, or when the user mentions App Store rejection, Play Console rejection, Resolution Center, Data Safety form, privacy nutrition labels, account deletion requirement, in app purchase rules, or app review.
---

# App Store Compliance Audit

This skill runs a full pre submission compliance audit against the Apple App Store Review Guidelines and the Google Play Developer Program Policies, then produces a fix plan ranked by severity. It exists because roughly one in four App Store submissions is rejected and Google blocked over 1.75 million Play submissions in 2025, almost always for the same handful of preventable causes.

## When to run it

- Before any upload to App Store Connect or the Play Console.
- After a rejection, to build the exact fix and appeal plan.
- During a release review, as a release blocker gate.

## Updating a published app

When the app is already on a store and a new version is being prepared, start with `python3 delivery/launchtower.py update` (see "Update a published app" in the repository `AGENTS.md`) and work from `update-status <ID>`. Run it before building or editing the store listing.

## How to run it

### Step 1. Locate the project and the reference

The compliance reference lives in the `app-store-compliance` repo. The key files are.

- `data/rejection-patterns.json` the machine readable taxonomy.
- `docs/APPLE.md` and `docs/GOOGLE-PLAY.md` the full rejection maps.
- `docs/PRE-SUBMISSION-CHECKLIST.md` the verifiable checklist.
- `docs/MISTAKE-PATTERNS.md` root causes, the appeal playbook, and real rejection case studies.
- `docs/BY-APP-TYPE.md` the rejection map routed by app type. Load the section that matches the app.
- `docs/ADVANCED-2026.md` the modern upload time and legal layer.
- `docs/EU-REGULATORY-2026.md` the EU legal hard rules with dated sources. the EU AI Act, the DMA and the Core Technology Fee, DSA trader status, and the European Accessibility Act. Load it for any app reaching EU users.
- `docs/GLOBAL-REGULATORY-2026.md` the USA and other-global legal hard rules with dated sources. COPPA, the US state App Store Accountability Acts, the external-link rules, the UK, Australia, Brazil, Canada, South Korea, India, and more, plus Apple's cross-region age-assurance spine. Load it for any app reaching those users.
- `docs/PLATFORM-MECHANICS-2026.md` the platform-mechanics and newer-policy hard rules with dated sources. macOS notarization, Guideline 4.2 and 4.3 with the June 2026 saturation tightening, reader apps, France ANSSI encryption, visionOS and watchOS and tvOS specifics, Android developer verification, Foreground Service types, Play Integrity, Play Billing v8, target API, Health Connect, and the cross-cutting CSAM, UGC, accessibility, sanctions, and PCI items. Load it for any app whose type touches these.
- `references/` the structured, AI loadable tree. Load `references/guidelines/by-app-type/<type>.md` for the app at hand and the relevant `references/rules/<category>.md` files for full context before judging.
- `templates/REVIEW-NOTES-TEMPLATE.md` the review notes template to hand the user for a new submission.
- `launchtower-guard.sh` the automated scanner. The install puts it in your tool's hooks folder, listed in Step 2.

For the strongest audit, also run the metadata layer. A large share of rejections live in the listing text, not the source.

```
bash scripts/pull-metadata.sh apple      # pulls the live listing into ./metadata via the asc CLI
python3 scripts/metadata-audit.py ./metadata        # audits name, subtitle, keywords, description, URLs
python3 scripts/metadata-audit.py ./metadata --propose   # writes suggested fixes, source copy untouched
python3 scripts/metadata-audit.py ./metadata/android --platform google   # Google Play limits and rules
python3 scripts/release-audit.py /path/to/app --metadata ./metadata     # static report, exit 2 blocked, 3 manual verification required
```

The metadata audit checks character limits, other platform mentions, future functionality, negative Apple sentiment, profanity, ranking and price claims, keyword formatting, missing privacy policy and subscription terms, China storefront AI references, and malformed URLs (pass `--check-urls` to also test that each URL loads). It audits every locale folder on its own, filled from a fastlane `default/` folder and parent folders like fastlane does, and names the locale in each finding. It flags a URL that is not a real http or https address, an Apple listing with no support URL, a Google listing with no contact email, and a subscription with no real Terms or EULA link. Run it, then re run it after applying fixes. That is the detect, propose, re validate loop.

The release audit blocks on any critical or high finding with exit 2. Otherwise it exits 3: it does not receive evidence for runtime, console or legal checks and cannot approve submission. The report separates static findings, scan problems and manual verification. Pass `--metadata` with the full pulled listing; missing required fields do not pass. Re-running the scanners does not complete manual checks. Use the checklist to record them for the applicable platforms, features and regions, with a reason for each not-applicable item. Fleet Sweep is an optional record of scope and owner actions, not a complete compliance certification.

For monitoring evolving developer requirements, also run the Apple Developer requirements monitor. This tracks 25 key categories against active developer news/announcements and maps updates directly to repository impact:

```
python3 scripts/monitor.py --project /path/to/app/project
```

Or simulate a simulated track update (e.g., "Privacy Manifests") to preview impact:

```
python3 scripts/monitor.py --project /path/to/app/project --simulate "Privacy Manifests"
```

The monitor determines repository impact, identifies affected files, generates migration tasks, estimates release impact, and drafts a complete pull request description.

### Step 2. Run the automated scan

Run the guard against the project root. Use the copy the install put in your tool's hooks folder.

| Tool | Guard |
|---|---|
| Claude Code | `~/.claude/hooks/launchtower-guard.sh` |
| Codex CLI | `~/.codex/hooks/launchtower-guard.sh` |
| Gemini CLI | `~/.gemini/hooks/launchtower-guard.sh` |
| OpenCode | `~/.config/opencode/hooks/launchtower-guard.sh` |
| Cursor | `~/.cursor/hooks/launchtower-guard.sh` |
| Copilot CLI | `~/.copilot/hooks/launchtower-guard.sh`, or under `$COPILOT_HOME` when set |
| Grok | `~/.grok/hooks/launchtower-guard.sh` |
| Qwen Code | `~/.qwen/hooks/launchtower-guard.sh`, or under `$QWEN_HOME` when set |
| Kimi Code | `~/.kimi-code/hooks/launchtower-guard.sh`, or under `$KIMI_CODE_HOME` when set |
| Factory Droid | `~/.factory/hooks/launchtower-guard.sh` |
| Auggie | `~/.augment/hooks/launchtower-guard.sh` |
| Windsurf | `~/.codeium/windsurf/hooks/launchtower-guard.sh` |
| From a checkout | `~/repositories/LaunchTower/agent-os/hooks/launchtower-guard.sh` (under `~/repositories/StoreGate/` if it was cloned before the rename) |

```
bash <guard path from the table> "/path/to/app/project"
```

The `scripts/` paths in this skill are relative to this skill's own folder.

It detects iOS and Android, scans for the rejection patterns, and prints findings ranked critical, high, medium. It exits 2 when a critical risk is present.

### Step 3. Run the human checks the scanner cannot see

Some rejection causes are not visible in code. Walk these by hand against the project.

- Is the production backend live and will it stay up during the entire review window.
- Is a working demo account provided in the Notes for Review or the Play test instructions.
- Do the privacy nutrition labels (Apple) and the Data Safety form (Google) match the real runtime behavior including every third party SDK. This is the single biggest cause on both stores.
- Do the screenshots show the app in use, not a splash or login screen.
- Does the listing claim only what the app actually does.
- For a new Google personal account, is the closed test of 12 testers over 14 days complete.
- Are the 2026 Apple age rating questions answered.
- For any app reaching EU, US, or other-global users, is the legal layer satisfied. the EU AI Act AI-disclosure and the European Accessibility Act, US COPPA and the state age-assurance laws, the DSA trader status, and the per-region 18-plus age gating. Store review does not check these. See `docs/EU-REGULATORY-2026.md` and `docs/GLOBAL-REGULATORY-2026.md`.
- Are the platform-mechanics gates satisfied for the app's type. macOS notarization, Guideline 4.2 and 4.3, reader-app rules, Android developer verification, Foreground Service types, Play Integrity, Play Billing v8, target API, Health Connect, and the cross-cutting CSAM, UGC, accessibility, deletion-URL, sanctions, and PCI items. See `docs/PLATFORM-MECHANICS-2026.md`.

### Step 4. Produce the fix plan

For every finding, output a table row. The pattern id, the platform, the cited guideline, the severity, the concrete fix, and the file or setting to change. Order by severity. Mark each critical as a release blocker.

### Step 5. If the app was already rejected

Read the exact guideline number the store cited, find the matching pattern in `data/rejection-patterns.json`, apply the fix, then follow the appeal playbook in `docs/MISTAKE-PATTERNS.md`. Never resubmit an unchanged build. On Google, a careless resubmit moves the account toward suspension.

## The two checks that matter most

If time is short, verify these two first, because they cause the majority of rejections across both stores.

1. A working demo account with a live backend.
2. A privacy declaration that matches actual runtime behavior, including every SDK.

## Output contract

The audit ends with a ranked findings table and a verdict. BLOCKED takes priority while any critical or high finding stands. Keep missing evidence and scan problems visible even when blockers exist. Otherwise, missing required scans, a missing or partial listing, or unverified applicable checklist items mean INCOMPLETE. Name the remaining work and its verification method.

A code scan's CLEAR only means no critical findings in that scan. Report clear to submit only after all applicable checklist items have current evidence; record a reason for every not-applicable item. Missing findings, silence and the static report do not supply that evidence. A single app can use the checklist directly; Fleet Sweep is optional and its READY verdict covers only its recorded scope and owner inputs.
