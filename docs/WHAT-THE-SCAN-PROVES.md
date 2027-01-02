# What the scan proves, and what it cannot

<!-- freshness: 60d -->

This page answers the questions developers asked most after the playbook spread on X in November 2026. About 300 replies were read and sorted by theme on 19 November 2026. Every answer points at a file in this repo, so you can check it rather than trust it.

## 1. The two halves of being ready

A clean scan and a ready submission are different things. The guard reads your project. A reviewer reads your running build, your store listing, and your review notes. Most painful rejections live in the second half.

| Half | What it covers | How you prove it |
|---|---|---|
| Checked by the scan | Selected patterns in source code, missing purpose-string keys in Info.plist, the privacy manifest, AndroidManifest permissions, Gradle and Xcode build settings, SDK names in your dependencies, placeholder text, signs of non-store payment code. Whether a purpose string fits its feature is a manual check | `bash agent-os/hooks/app-store-compliance-guard.sh "/path/to/app"` |
| Checked in the built file | What libraries and the build added. The merged Android manifest, 16 KB support of every 64-bit library, signing, the iOS SDK, the signature of every embedded framework, and the privacy manifests inside the app. It reports a missing manifest for an SDK on Apple's list and for code that uses a required reason API. An SDK built into the app binary itself is not seen | `python3 scripts/artifact-audit.py App.ipa` (or an `.apk` or `.aab`) |
| Only a person can prove | A demo account that signs in, a backend that is live and holds test data, review notes that say where each feature is, screenshots of this build for each device family you support, account deletion working on a real device, privacy labels that match real traffic, an in-app purchase the reviewer can reach | `.app-review-readiness.json`, read by the same guard |

Since version 2.5.0 the guard prints both halves on every run. With no readiness file it says plainly which checks it could not see. Copy [the template](../templates/app-review-readiness.json) into your app folder, test each item on the release build, write `pass`, `fail`, `n/a`, or `todo`, and set `checked_on` to that day.

- A check marked `fail` always blocks, so a broken demo login stops the submission the same way a missing purpose string does.
- Set `"enforce": true` in the file, or `APP_STORE_GUARD_REQUIRE_READINESS=1`, and any check still `todo` blocks too. Use this in CI.
- A readiness file that exists but cannot be read always blocks, whatever the settings, because a fail inside it cannot be seen. That covers broken JSON, a check value that is not plain text, a folder or broken link with the readiness file's name, and a machine with no python3. A file saved as UTF-8 with a byte order mark, UTF-16, or UTF-32 is read normally.
- `n/a` counts only with a reason under `notes` for that check. The privacy labels check never accepts `n/a`, because every app has one.
- A `checked_on` date older than 30 days, missing, or in the future is flagged, because a pass on last month's build says nothing about this one.
- In a monorepo each app is read on its own. The guard uses the nearest file above each app, up to the workspace root, and names the file it used. In a single app tree it reads only the file in the folder you scan. If another readiness file sits up to eight folders below it, outside node_modules, Pods, .pub-cache, and .git, the report names one as not read, so scan that app folder to use it. A repeated key in the file is reported, and a recorded fail among its values still counts.

Free flows do part of this work on your running app. They test account deletion, Restore Purchases and the Sign in with Apple button. A person still checks that the data is gone and finishes one Apple sign in. See [Runtime proof](RUNTIME-PROOF.md).

### The listing and the built file in the same run

- When a fastlane `metadata` folder sits beside the app, the guard audits it too and prints `Listing.` lines. They are advice. The verdict is about the code. `APP_STORE_GUARD_LISTING=0` turns them off. `scripts/release-audit.py` does block on a listing finding.
- When a submit command names an `.ipa`, `.apk` or `.aab`, the guard reads that file and prints `Built file.` lines. They are advice as well, so a submit that passed before still passes. Set `APP_STORE_GUARD_ARTIFACT=block` to make a critical one block, and a file that could not be read in full, or `0` to turn the check off. That mode also blocks when it could not check a named file at all, because the file option of fastlane, `altool`, `iTMSTransporter` or `eas submit` holds a variable or a wildcard, the same command still has to build it, or the command names more than three. Build first, then upload with the full path. A path set inside a Fastfile or another script is not seen. The guard gives each file 20 seconds and says when that was too short. `APP_STORE_ARTIFACT_SECONDS` raises it. A scan by hand names a built file in the usual output folders and gives the command that reads it.
- `scripts/release-audit.py --artifact <file>` adds the built file to the release report, and a critical or high finding there blocks.

The full manual walk is [the pre-submission checklist](PRE-SUBMISSION-CHECKLIST.md). For the review notes themselves, use [the review notes template](../templates/REVIEW-NOTES-TEMPLATE.md).

## 2. How current are the rules

A stale checklist gives false confidence, and several people said that is worse than none. So every report now opens with a line like this.

```
Rule pack. v2.5.0. Its 109 dated sources were verified between 2026-07-13 and 2026-11-21 (newest 0 days ago). The checks run against this dated snapshot, not the live guideline pages.
Rule pack. 2 of 109 dated sources were last verified more than 60 days ago, so their rules may have changed since. Each one carries its date as verified_on in data/regulatory-deadlines.json.
```

- The checks are a snapshot, not a live read of Apple's or Google's pages. Each deadline in [data/regulatory-deadlines.json](../data/regulatory-deadlines.json) carries the `source_url` it was read from and the `verified_on` day.
- The line shows the oldest and newest source date, and counts the sources older than the window, so one fresh record cannot hide old ones. When even the newest source is past 60 days, the guard prints `Rule pack STALE` and the command to update. Change the window with `APP_STORE_GUARD_STALE_DAYS`. If the date cannot be read or compared, it says freshness was not checked rather than staying quiet.
- Sweeps run about every two months and are written up as gap analyses, the latest [November 2026](GAP-ANALYSIS-2026-11.md). Between sweeps the monitors in `scripts/monitor*.py` watch Apple's news feed and the Play policy pages.

## 3. Both stores, at similar depth

The playbook covers the Apple App Store and Google Play. People asked whether Play is an afterthought. It is not, as the counts below show (taken from this repo on 21 November 2026).

| | Apple | Google Play | Both |
|---|---|---|---|
| Rejection patterns in `data/rejection-patterns.json` | 62 | 43 | 13 |
| Distinct code checks in the guard | 34 | 38 (20 Play policy, 18 Android build) | 5 |
| Rule map | [APPLE.md](APPLE.md) | [GOOGLE-PLAY.md](GOOGLE-PLAY.md) | [MISTAKE-PATTERNS.md](MISTAKE-PATTERNS.md) |

On Play, the guard reads every `AndroidManifest.xml` for sensitive permissions (background location, SMS and call log, all files, accessibility, photos and videos, foreground service special use), checks target SDK and 64-bit ABIs in Gradle, looks for Play Billing on digital goods, and flags analytics or ad SDKs so you verify the Data Safety form. A screenshot that does not match the build is a manual check on both stores.

The Mac App Store shares Apple's guidelines and is covered where the code is shared. Notarization and Developer ID for apps outside the store are in [PLATFORM-MECHANICS-2026.md](PLATFORM-MECHANICS-2026.md).

Not covered by the guard. the rules of Huawei AppGallery and the other Chinese Android stores, Samsung Galaxy Store, and the rest. Their review rules are summarised in [OTHER-STORES.md](OTHER-STORES.md) for reading, with no code checks behind them. A new personal Google Play account also needs a closed test with at least 12 testers for 14 days in a row before production. The guard cannot see Play Console, so that one is a checklist item.

## 4. Guideline 4.3 spam and 4.2 minimum functionality, honestly

Many replies asked about 4.3, often after eight or ten rejections. A static scan cannot decide 4.3. Apple judges it on whether your binary, metadata, and concept look like apps already in the store, including apps from other developers, and that store is not in your repo.

What the playbook does for 4.3 and 4.2.

- Flags a WebView, Capacitor, or Cordova shell with almost no native features (IONIC-4.2-THIN-WRAPPER). It is a heuristic, not a verdict.
- Names the process causes behind 4.3 in [MISTAKE-PATTERNS.md](MISTAKE-PATTERNS.md). Many near identical apps from one account, template or reseller apps, duplicate bundle IDs for variations, and a low effort entry in a saturated niche.
- Gives the reply that works in [the appeal playbook](MISTAKE-PATTERNS.md#the-appeal-playbook). Do not resubmit blind. Answer App Review point by point in Resolution Center, say what is unique and who it is for, and attach a short screen recording of the feature that makes the difference.

What it cannot do. Tell you that your concept is too close to someone else's. Treat any tool that claims it can with suspicion.

## 5. Rejections people reported, and whether this catches them

Taken from rejection reasons developers described in public replies in November 2026. They are the developers' own accounts, not verified rejection letters. Where a reason was vague, the row says so.

| Reported reason | Caught by | Strength |
|---|---|---|
| Missing privacy manifest, purpose strings that did not match | Guard. APPLE-PRIVACY-MANIFEST-MISSING and APPLE-5.1.1-MISSING-USAGE-DESCRIPTION for a missing key, plus `scripts/validate-privacy-manifest.py`. Whether the wording fits the feature is not checked | Scan for missing keys, a person for the wording |
| Onboarding button said "Allow permissions" before the location prompt, Apple wanted "Continue" | Guard. APPLE-5.1.1-PRE-PROMPT-ALLOW-BUTTON, new in 2.5.0, when the button and the permission request sit in the same file | Scan, medium, reported as possible |
| Reviewer could not log in | Guard. APPLE-2.1-STAGING-BACKEND for a staging or localhost backend, plus `demo_account` in the readiness file | Scan flags part, a person proves the rest |
| Reviewer could not find the in-app purchase | `iap_reachable_by_reviewer` and `review_notes` in the readiness file | Person |
| Five of six rejections were account information and the privacy policy | Guard. APPLE-5.1.1-MISSING-PRIVACY-POLICY and GOOGLE-MISSING-PRIVACY-POLICY, `scripts/metadata-audit.py` for the listing URL | Partial |
| Naming Google Play or an Android API inside the iOS app | `scripts/metadata-audit.py` APPLE-2.3-CROSS-PLATFORM-REFERENCE on listing text. Strings inside the binary are not checked | Partial |
| AI-built web wrapper bounced under 4.2 | Guard. IONIC-4.2-THIN-WRAPPER for WebView shells | Scan, heuristic |
| 4.3(a) and 4.3(b) spam, duplicate app, saturated niche | Not decidable by a scan. See section 4 | Guidance only |
| UI not "1:1 and consistent across screens" | Not covered. The reason as reported is too vague to map to one guideline | None |
| iPad layout and iPad screenshots | `screenshots_match_build` in the readiness file. Layout on iPad is not scanned | Person |
| Trial or intro offer text shown to an Apple ID that already used it | Not scanned. Check `Product.SubscriptionInfo.isEligibleForIntroOffer` (StoreKit 2) before you show trial wording, and state what is charged after the trial (3.1.2(a)) | Guidance only |
| Account deletion that let the account sign back in | Guard. APPLE-5.1.1-NO-ACCOUNT-DELETION and APPLE-ACCOUNT-DELETION-WEAK, plus `account_deletion_device_test` in the readiness file and [a flow that deletes the account and tries the login again](RUNTIME-PROOF.md) | Scan finds the flow, the runtime flow shows the old login is refused, a person checks the data is gone |
| Permissions pulled in by a third-party SDK | Guard. APPLE-5.1.2-MISSING-ATT for tracking SDKs, APPLE-PRIVACY-MANIFEST-MISSING for required reason SDKs, GOOGLE-DATASAFETY-MISMATCH for analytics and ad SDKs. `scripts/artifact-audit.py` reads the merged manifest, so it also sees a permission a library added | Partial |

Rows marked None or Guidance only are the honest gaps. If you were rejected for one of them, [open an issue](https://github.com/mjmirza/app-store-compliance/issues) with the guideline number from the letter and it becomes a check or a documented pattern.

## 6. A clear scan is not an approval

`CLEAR.` means no critical risk in what the scan can see. It does not mean Apple or Google will approve. Reviewers are people, and a submission can still be rejected on a judgment call. What the playbook saves is the extra round after a rejection you could have prevented, not the queue time itself.

On queue time, Apple's App Review page says at least 50 percent of submissions are reviewed in under 24 hours and 90 percent in under 48 hours ([Apple](https://developer.apple.com/distribute/app-review/)). Developers in the replies saw anything from same day to five weeks, longest for new apps and for the round after a rejection. If a critical bug fix is stuck, Apple accepts expedited review requests with the steps to reproduce the bug.

## 7. When the guard runs, and what its exit code means

Run by hand, the report ends with a verdict, and the exit code matches it. A `Next.` line with the step to take can follow it.

| Exit | Verdict line | Meaning |
|---|---|---|
| 0 | `CLEAR.` | No critical risk in what the scan can see. Not an approval |
| 2 | `BLOCKED.` | A critical risk in the code, or a manual check recorded as failed |
| 1 | `NOT CHECKED.` | No iOS or Android project was found, or the disk took no more data, so nothing was proven. Treat it as a failure in CI, never as a pass |

`APP_STORE_GUARD_OK=1` turns a block into exit 0 with the line `APP_STORE_GUARD_OK set.`, and the run is logged. Use it only for a finding you have checked by hand.

That override lets every finding through at once. When one critical finding is a false positive you have reviewed, record it in `compliance-waivers.txt` at the root of the folder you scan, one line each. Copy `templates/compliance-waivers.example.txt` to start.

```
APPLE-2.1-STAGING-BACKEND | App/HostCheck.swift | 2027-03-01 | allow list for user-owned devices, no backend call
```

- The four parts are the finding ID, the file as the guard prints it without the line number, the last day the waiver holds, and the reason. When the scan covers several apps, write the path from the folder you scan, such as `apps/shop/App/HostCheck.swift`.
- A waiver covers one rule in one file. The guard checks the other files again, so the same rule in another file still blocks, and so does every other rule. If that second check cannot run, the finding fires and the report says so. A waiver can add time to a scan, because the other files are read again.
- Within the waived file the waiver covers every match, also one added later. The report lists the matching line numbers, the first 20 and a count of the rest, so read them at each review.
- Only the critical rules in this list can be waived, because only their other files can be checked again in full. A line for any other rule waives nothing and the report says so. A finding printed without a file, and a failed manual readiness check, can never be waived.
  - `APPLE-2.1-STAGING-BACKEND`
  - `APPLE-3.1.1-EXTERNAL-PAYMENT`
  - `APPLE-4.0-SIWA-RELAY-DOMAIN`
  - `APPLE-5.1.1-MISSING-USAGE-DESCRIPTION`
  - `APPLE-5.1.1-NO-ACCOUNT-DELETION`
  - `APPLE-ASCAPI-AGERATING-ENDPOINT-REMOVED`
  - `APPLE-GAMBLING-BRAZIL-LICENSE`
  - `APPLE-PRIVACY-MANIFEST-MISSING`
  - `RN-PRIVACY-MANIFEST-MISSING`
  - `IONIC-UIWEBVIEW-DEPRECATED`
  - `ANDROID-HEALTH-PERMISSIONS`
  - `ANDROID-USER-DATA-DISCLOSURE`
  - `GOOGLE-ANON-CHAT-MINOR-BLOCK`
  - `GOOGLE-PERM-ACCESSIBILITY-MISUSE`
  - `GOOGLE-PERM-ALL-FILES`
  - `GOOGLE-PERM-BACKGROUND-LOCATION`
  - `GOOGLE-PERM-SMS-CALLLOG`
  - `GOOGLE-PLAY-AGE-SIGNALS-MISUSE`
  - `GOOGLE-PLAY-BILLING`
  - `WEB-COOKIE-CONSENT`
  - `WEB-GDPR-COMPLIANCE`
- The expiry is at most 180 days out. An expired, incomplete, repeated or misspelled line waives nothing, and the report names it. It also names a line that no finding used. Only the first 64 KB of the file are read, and the report says when there is more. A line longer than 4096 characters waives nothing.
- The file must be a regular file that the guard can read. A symbolic link waives nothing, and the report says why.
- A waived finding still prints as `[WAIVED]` with its reason and expiry. It leaves the critical count, so the exit code can become 0.
- Anyone who can edit the project can add a line, so review the file like code. Set `APP_STORE_GUARD_NO_WAIVERS=1` to ignore it, for example in a CI gate. Any value except empty or `0` does the same. Fleet Sweep always ignores it and reads only its own signed ledger, see [Fleet Sweep](FLEET-SWEEP.md). `scripts/release-audit.py` ignores it too, so its report lists every finding.

A run by hand reads the file. A hook does not, because the AI tool it guards can write that file just before it submits. The block message then says the file was not read. To let a hook use it, set `APP_STORE_GUARD_WAIVERS=1` in the environment the hook starts with, for example by starting the AI tool from a shell where you exported it. Writing it into the submit command does nothing, the same as for `APP_STORE_GUARD_OK`. Keep it out of settings files that the AI tool may edit. The hook then prints every waived critical on stderr and logs the run.

As a hook inside an AI coding tool, the guard runs only when that tool is about to run a submit command (fastlane, eas submit, xcrun altool, a Gradle release bundle, and the others in [the command list](CROSS-PLATFORM-FRAMEWORKS.md#submission-commands-the-guard-recognizes)). Two things follow.

- A `NOT CHECKED` result lets the command through by default, so a hook never blocks work in a folder that is not an app. Set `APP_STORE_GUARD_BLOCK_UNCHECKED=1` to block it instead.
- A submit you start yourself in a terminal, or in CI, does not pass through the hook. Call the guard there too. In a CI step, run it against the app folder and stop on any exit code other than 0.

```
bash /path/to/app-store-compliance/agent-os/hooks/app-store-compliance-guard.sh "$PWD"
```

In Fastlane, the same command in a `before_all` block with `sh(...)` stops the lane, because `sh` fails on a non-zero exit.

## 8. Is it safe to run

Read the scripts before you trust them, whatever the star count. Here is what to look for.

- The guard is one Bash file, [agent-os/hooks/app-store-compliance-guard.sh](../agent-os/hooks/app-store-compliance-guard.sh). It reads your project and writes only its own temporary files, which it deletes on exit. It never edits, moves, or deletes a file in your app.
- Source in a folder that a symbolic link brings in from outside the project is not read. The report names such folders on a `Linked source.` line, so you can check them by hand, or scan them inside a copy of the project.
- The guard makes no network call. It runs Python 3 only on local files, for the deadline list, the readiness file, the manifest validator, the store listing, the built file named in a submit command and the checks that need to parse code. On Windows it uses `python3`, `python` or `py`, whichever starts first. Without Python 3 those checks do not run or read less of the code, and the report says so. When `node` is installed it also runs `npm root -g` to find `@babel/parser`, and loads that parser, or the one `BABEL_PARSER_DIR` names, to read JS and TS strings. It never loads a parser from inside the scanned project, or from a linked app folder outside it, unless `APP_STORE_GUARD_TRUST_PROJECT_BABEL=1` is set.
- The monitors in `scripts/monitor*.py` do fetch Apple and Google pages, and only when you run them.
- `scripts/install.sh` writes to your AI tool's config folder and backs up any settings file it changes. Run `bash scripts/install.sh --dry-run` first to see every write.
- To be stricter, run the guard in a container or a throwaway VM with your project mounted read only.

Found a security issue in the scripts? Report it privately as described in [SECURITY.md](../.github/SECURITY.md).
