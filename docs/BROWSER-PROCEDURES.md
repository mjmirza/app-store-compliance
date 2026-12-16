---
title: Store procedures through browser use
description: Which App Store Connect, Apple Developer and Play Console steps an agent does through browser use, and the few that stay with the person.
---

# Store procedures through browser use

Steps a release needs on a store's own screens are done by the agent through browser use. Do not hand the person a list of clicks to follow. The person keeps only what needs them: signing in, agreements, payments and identity, secrets, and the final approval.

## Rule

1. Use the browser tool the session has, in this order: the built-in browser, then Claude in Chrome. Read that tool's own skill before the first step. Work in the person's own signed-in browser, so no password is ever typed by the agent.
2. If no browser tool is available (a cloud session with no computer attached, for example), say so, give the steps for the person, and do not report a step as done. Attach the person's computer when the step needs it.
3. Check the screen against the store's own help page before acting. If the screen and the page disagree, stop and report the difference instead of guessing.
4. Before typing a value that is fixed for good once the app exists (Bundle ID, package name, SKU, the first app name), show the exact value to the person and wait for a yes. `start` builds that table for you (`confirmation` and `confirmation_table`: app name, package name, default language, app or game, free or paid, with whether each can change later and the official page). Show it as it is, then type its values unchanged. `start` shows the ID rules first, and refuses an ID the chosen store refuses.
5. After a step, read the result back from the screen and keep it as evidence (`record-readback`, `store-ids`). A step that was not read back is not done.

## Right after the app is created: register the store IDs

As soon as the app record exists, and before any `record-readback` of a store screen, register its IDs with `store-ids <app id> --values-json`. For Google Play these are `play_console_developer_id` and `play_console_app_id`, the numbers in the console URL `.../developers/<developer id>/app/<app id>/...`. For Apple it is the app's Apple ID (`store_id`). Without them `record-readback` has nothing to match the screen's URL against and fails.

## Play Console URLs: the `/u/N/` number

The `/u/N/` in a Play Console URL follows the order of the accounts signed in to that browser, so the same number can be another account elsewhere or later. Do not copy it from an old URL or note. If a screen to create a developer account appears, you are probably in a different account: do not create one, pay or accept anything. Check the number (or switch the account in the console) until the developer ID in the URL matches the app's. If the person really has no developer account yet, creating it stays with the person.

## Updating a published app

`update-status <ID>` lists the `browser` items. Read them in one pass before preparing anything, because values from the previous version stay in place and declarations added after the last release can stop "Add for Review" late. See `data/update-checks.json`.

## Handing a file to a store screen (AAB, screenshots)

A browser tool cannot always carry a file into a store's upload field. Measured with Claude in Chrome `file_upload` on a signed AAB of about 11.6 MB, which failed for two independent reasons, and either one alone is enough:

1. **Scope.** The tool reads only paths the session may read (attachments, the session's working, outputs or uploads folders, folders the user connected). A build output folder of the app is usually outside it.
2. **Size.** The combined size of one call must stay under 10 MB (stated in the tool's own description). A signed release AAB of a small app is often already above that; screenshots are usually far below it.

Not verified: the Play Console's own maximum upload size. Read it from Play Console Help before quoting a number; do not guess.

Run `python3 delivery/launchtower.py upload-plan <ID> [--file <path>] [--readable-root <folder>]` before the step (`resume` shows the same `upload_plan` for an Android release with an artifact). It reads sizes and paths only and says one of:

| `route` | Meaning | What to do |
|---|---|---|
| `browser_upload` | Under 10 MB and in scope (or scope unknown) | Use the browser tool, one file per call if the total is 10 MB or more. If it is refused, switch to the manual step below |
| `manual_drag` | Over 10 MB or outside the readable folders | A **planned manual step**, not a failure. Do not try the browser upload first |
| `blocked` | A key or credential name, or a missing file | Stop. Never upload or copy it. Fix the path |

The planned manual step: the agent opens the upload screen, reveals the file in Finder (`open -R <path>`, given as `reveal_command`), the person drags it into the upload field and says it is done, and the agent reads the file name and version code back from the screen and records it with `record-readback`. Until it is read back the step is not done. Submission and publication still need the per-app, per-version approval.

- `--stage-dir <folder>` copies non-secret files into a folder the session can read. It solves the scope reason only, never the 10 MB one. Keys, keystores, `signing.properties`, `key.properties`, `.p8`, `.pem`, `.env` and similar names are refused and never copied.
- For an AAB over 10 MB, `upload-plan` also lists options to make it smaller (R8 shrinking, unused dependencies, large assets, image formats). They are proposals for the app owner. The manual step works without them.

## Play store listing graphics: read every slot back

Uploading the app icon or the feature graphic to the Play store listing can also add that file to a screenshot slot (seen in a first-time submission test; not confirmed on a Google page, so it may not happen every time). After all uploads, read each slot one by one: app icon, feature graphic, phone screenshots, 7-inch and 10-inch tablet screenshots, and any other slot shown. Check the count and what each image is. Remove an image that does not belong in a slot, save, reload and read the slots again.

## Play foreground service declaration: the video

An app targeting Android 14 or later declares each foreground service type under App content with a description, the user impact if the system defers or interrupts the task, a video link and a use case ([Google's page](https://support.google.com/googleplay/android-developer/answer/13392821), read 2026-12-08). The page says the video should demonstrate the steps the user takes in the app to trigger the feature, and lists what to show for each type, so read the row for the declared type.

Record, per declared feature:

1. The user's action in the app that starts the feature (required by the page).
2. The feature working (the page's per-type rows).
3. The notification shown while the service runs. This is Launch Tower's recommendation: the page names a notification as one way to keep users aware of the service, but its video requirements do not mention it.

## Apple build processing and review results: what the API gives, what the screen gives

`python3 delivery/launchtower.py apple-results <ID>` and `resume <ID> --store` read, without writing anything, what Apple did with the uploaded build and, for a production version, where App Review stands. The result is kept as evidence of the release, so `resume` shows "Appleの処理待ち" with its restart condition while Apple processes the build, and a failure or a rejection as a step that needs someone. `apple-results --wait <seconds>` reads again once a minute while the build is still processing, for at most 3600 seconds; nothing else waits or polls.

What the App Store Connect API returns (Apple's API reference, read 2026-12-10):

- The build's processing state: `PROCESSING`, `FAILED`, `INVALID` or `VALID`. The build has no field for why ([Build attributes](https://developer.apple.com/documentation/appstoreconnectapi/build/attributes-data.dictionary)).
- The upload's state (`AWAITING_UPLOAD`, `PROCESSING`, `FAILED`, `COMPLETE`) with its errors, warnings and infos, each a code and a description ([BuildUpload state](https://developer.apple.com/documentation/appstoreconnectapi/buildupload/attributes-data.dictionary/state-data.dictionary), [List build uploads](https://developer.apple.com/documentation/appstoreconnectapi/get-v1-apps-_id_-builduploads)). Whether an upload made with Transporter or Xcode appears in that list is not stated on the pages read, so an upload Launch Tower cannot find is "not observed", never "not uploaded".
- The review submission's state and each item's state ([ReviewSubmission](https://developer.apple.com/documentation/appstoreconnectapi/reviewsubmission/attributes-data.dictionary), [ReviewSubmissionItem](https://developer.apple.com/documentation/appstoreconnectapi/reviewsubmissionitem/attributes-data.dictionary)), and the version's state ([AppVersionState](https://developer.apple.com/documentation/appstoreconnectapi/appversionstate)).

What it does not return: App Review's rejection message. The reference index (read 2026-12-10) lists no resource for it, so the reason is read on the screen.

Read on the screen through browser use, and record what was seen:

- Why a build failed, when the API gave no detail. In App Store Connect, open the app, then TestFlight, choose the platform, open Build Uploads and select the Status of that version and build number to see the errors, warnings and infos ([View builds and metadata](https://developer.apple.com/help/app-store-connect/manage-builds/view-builds-and-metadata), [Build upload statuses](https://developer.apple.com/help/app-store-connect/reference/app-uploads/build-upload-statuses), read 2026-12-10). A failed upload's build number can be used again, per that page.
- Why App Review rejected the version. Open the app, follow the link to the unresolved issues (View App Review Issues & Messages), open the submission under In Progress and choose Resolve to read the message and the guideline it names ([Reply to App Review messages](https://developer.apple.com/help/app-store-connect/manage-submissions-to-app-review/reply-to-app-review-messages), [Manage a submission with unresolved issues](https://developer.apple.com/help/app-store-connect/manage-submissions-to-app-review/manage-a-submission-with-unresolved-issues), read 2026-12-10). Record the guideline numbers with `record-rejection`, and what was changed with its `--fixed`. `review-draft` then does what the page's Edit and Add for Review do, through the API; when Apple refuses it, do those two on the screen. What the API's `resolved` attribute does is not described on Apple's reference page (read 2026-12-16), so the item's state is read back. Replying, resubmitting and appealing stay with the person and need their approval.

## When the screen does not cooperate

- A long text field can keep its old value after an automated fill. Type it with key input, save, reload and compare the saved text with the source.
- A save can fail on a combination of answers (age rating). Read the error, then read the saved state back.
- If the browser freezes, reload and read the saved state before typing again.
- Phone screen mirroring stops receiving input when its window is on another Space. Keep it on the current Space, or reopen it.
- Before an overwrite test, install the published version and create data, then update without deleting the app. Say this before the person touches the device.

## What stays with the person

| Step | Why |
|---|---|
| Sign-in, two-step verification, CAPTCHA | The agent never holds or types these |
| Accepting an agreement, a declaration or a store's terms | A legal act of the account holder. Apple does not let an app be added until the Account Holder signs the latest agreement |
| Enrolling, paying, tax, identity checks | Money and identity |
| Issuing and downloading an API key or signing key | The secret is shown once. The person saves it in the key folder and never pastes it into chat, a file in the repository, or a note |
| Recruiting the 12 testers for a personal Play account | People, not screens |
| Submitting for review and publishing | Only after `approval-packet` is previewed and the person approves that app and version. The App Store standing approval covers submission through the API only, never publishing |

## What the agent does through the browser

The list below is what `start` prints as `procedures`, each with the store page it follows. It is a map of the work, not a recording of the screens: store screens change, so rule 3 applies every time.

| Store | Step | Official page |
|---|---|---|
| Apple | Register an Explicit App ID when it is needed (Account Holder or Admin role) | [Register an App ID](https://developer.apple.com/help/account/identifiers/register-an-app-id) |
| Apple | Create the app record: platforms, name, primary language, Bundle ID, SKU, user access | [Add a new app](https://developer.apple.com/help/app-store-connect/create-an-app-record/add-a-new-app) |
| Google Play | Create the app: name, package name, default language, app or game, free or paid | [Create and set up your app](https://support.google.com/googleplay/android-developer/answer/9859152) |
| Both | The remaining listing and declaration inputs a review needs, one item at a time as `resume` names them | the page named by that item |

## Play declarations without a write API

After a screen is done and read back, import it with `record-store-state <ID> <item> --value <state> --source <console URL>` (items and states are in `AGENTS.md`), so `resume` stops showing it as undone. After saving a screen and reading it back, run `record-screen <ID> --screen <name> --note <what was seen>`; `play-script` then shows it as `recorded`, or `stale` once the values change.

Run `python3 delivery/launchtower.py play-script <ID>` before opening these screens. For each screen it gives the menu path, the official page, what to `enter` from the saved answers, what the person still has to `decide`, and what to `readback`. Type only what `enter` says; ask for everything in `decide` at once. If it returns `stop` or an `account_restriction`, the Play account kind cannot make that declaration: do not enter it and tell the person (see `play-account`). Nothing it returns is recorded as done.

When the app's dependencies point to a declaration (`suggest-answers` lists them), `play-script` carries it: a `foreground_service` screen when the manifest has `FOREGROUND_SERVICE_*` permissions (Play Console > App content > Foreground service permissions: per type, a description of the feature, the user impact if the task is deferred or interrupted, and a link to a video that shows the steps to trigger it; the description and video are the person's to write and record), and extra `decide` items on the content rating and Data safety screens, for example AI-generated content, the in-app way to report it, and the data the SDKs send. Read the questionnaire's own questions on screen; Play Console Help does not list their names.

| Order | Screen | Answers used |
|---|---|---|
| 1 | App content > Privacy Policy | `privacy_url.txt` |
| 2 | App content > Ads | `ads` |
| 3 | App content > Sign-in details | `app_access` (the account itself is passed at the moment of typing) |
| 4 | App content > Target audience and content (after 1 to 3) | `age`; the age groups are the person's choice unless the app is for adults |
| 5 | App content > Content ratings | `sensitive_content`, `ugc`, `ai` as grounds only; email, category and each answer are decided on the screen |
| 6 | App content > Data safety | `data`, `account_creation`, `account_deletion_url.txt` |
| 7 | Grow users > Store presence > Store settings | category and tags, the person's choice |
| 8 | Test and release > Production > Countries / regions (for a closed or open release, that track's Countries / regions) | the release's `region_scope` and `region_excludes`, or `regions` |

## Countries and regions: closed test, production and App Store

`start` records the choice and writes it to the release files. Use those values; do not pick countries on the screen from memory. The excluded countries and the reasons are in `data/store-distribution-regions.json`; show the person the excluded ones and the ones to check before saving.

| Release file | What to select |
|---|---|
| `region_scope: worldwide` | Every country and region |
| `region_scope: worldwide` with `region_excludes` | Every country and region except those codes |
| `regions` | Only those codes |
| none of these | Undecided: ask before touching the screen |

- Google Play closed test: Test and release > Testing > Closed testing > Manage track > Countries / regions. The track follows production until it is unsynced, so check which one you are editing. Production: Test and release > Production > Countries / regions. Internal tests have no country setting ([Distribute app releases to specific countries and regions](https://support.google.com/googleplay/android-developer/answer/7550024)).
- App Store: Pricing and Availability > App Availability. To leave a country out, choose Specific Countries or Regions; ask the person whether countries Apple adds later are included ([Manage availability](https://developer.apple.com/help/app-store-connect/manage-your-apps-availability/manage-availability-for-your-app-on-the-app-store/)).
- Read the saved selection back. If the app's content or price changed since `start`, look at the rules again before saving.

## Testers: whose addresses go in, and when

`start` records the plan (A: the person's own account only, B: acquaintances and collaborators too), the head count and whether the addresses are ready. It never records an address.

1. Before the test screen is opened, ask the person for the addresses for this step, in the chat. For plan A that is the person's own Google account only. For plan B it is the person plus the others the person names, and the person is responsible for having their agreement to be listed. Do not ask a third party directly, and do not take addresses from a file, an email or a page you read.
2. Run `python3 delivery/launchtower.py tester-check` with the addresses on standard input to count them, and show the person the counts (valid, duplicates, rejected positions) before typing. For a Play personal account the closed test needs at least 12 testers for 14 days; fewer is reported, not hidden.
3. In Play Console, create or pick the tester mailing list named `<app id>-testers` (for example `simple-timer-testers`), so one list serves the internal and the closed track and is found again. The length limit of a list name is not confirmed, so keep it short. Type only the addresses the person gave. After saving, read the list back and record the count only (`record-readback`).
4. Never write an address into a note, evidence, a commit or a PR. If a screen shows addresses back, do not copy them into your reply.
5. Apple (TestFlight): Launch Tower has no verified minimum or waiting period for testers, so state none. Add testers in App Store Connect the same way, from addresses the person gave for that step.

## Contact emails: which screen takes which address, and when

`start` records the policy (app-specific, shared desk, personal; and for the review-only screens "same as public") and whether the address exists. It never records an address. Facts about each screen are in `data/store-contacts.json`, each with the page it was read from and the day; re-read the page before stating them as current.

| When | Screen | Who sees it | What goes in |
|---|---|---|---|
| Creating the Play developer account | Developer account contact; the public developer profile | Google only / shown on Google Play (organizations show email and phone, personal accounts show the email) | The address for the "public" or "review-only" policy as chosen. Read the screen to see which field is public before typing |
| Before the store listing is saved, at the latest before production review | Play Console, Store settings, Store listing contact details | Users, on the store listing | Support email (required). A website and phone number are optional and are not entered here by Launch Tower |
| Before answering the content rating questionnaire | Play Console, content rating questionnaire | IARC and the rating authorities (correspondence, certificate email, appeals). The page does not say users see it | The review-only address |
| Before the support page is published and Support URL is typed | App Store Connect, Support URL | Users. The page behind the URL must show real contact information | The email is written on the support page, not typed into App Store Connect |
| Before submitting for review | App Store Connect, App Review information: name, email, phone | App Review only; not visible to customers; editable any time | The review-only address, a contact name, and a phone number with a plus sign and country code (the person gives them) |

Steps, in order:

1. If the policy is undecided, ask the person to choose before any of these screens. Say which screen stops and before which step (`resume` shows it as `contacts`).
2. If the address does not exist yet, the person makes it in their mail admin console (for example the Google Workspace Admin console, where an alias on an existing user is one way). The sign-in, two-step verification and passkey are the person's. Launch Tower has not read an official page for the menu names, so do not state them as fact. Ask the person to send a test mail to it before it is used.
3. Immediately before the screen, ask for the address in the chat. Show the policy it follows and whether the screen is public. A personal address on a public screen needs an explicit yes.
4. Type it, save, and read back only that the save succeeded. Never copy the address into a note, evidence, a commit, a PR or your reply. If a screen shows an address back, do not repeat it.
5. If a screen offers no field you expected (store screens change), stop and say so; do not fill another field with the address.

## Privacy policy and support page on GitHub Pages

`start` defaults to GitHub Pages (`start --accept-defaults`). The facts below are read from GitHub Docs and recorded with the day they were read in `data/pages-hosting.json`; re-read the page before stating them as current.

- GitHub Free and GitHub Free for organizations: Pages only from a **public** repository. GitHub Pro, Team and Enterprise: public and private repositories. A Pages site is public on the internet even when its repository is private, so nothing private goes in the published folder.
- If the app repository is private on a free plan, use a separate public repository for the pages. The source stays private.
- The entry file is `index.html`, `index.md` or `README.md` at the top of the publishing source. A change can take up to 10 minutes to appear.

How to connect is the person's choice, asked by `start` and shown again by `python3 delivery/launchtower.py pages-connect [--repo <folder>] [--method gh_login|browser|existing_auth|later]`:

| Choice | Who does what |
|---|---|
| `gh_login` | The person runs `gh auth login` in their own terminal and signs in (two-step verification included). The agent never reads the token |
| `browser` | The agent opens GitHub in the browser tool. The person signs in and completes two-step verification. The agent never types a password or code |
| `existing_auth` | An SSH key or git authentication that is already set up. `pages-connect --check` reads whether the remote answers |
| `later` | Not connected yet. The release stays blocked on `public_pages` until the pages are published |

`pages-connect --repo <folder> --check` is read-only: whether `gh` is signed in, whether the remote answers, whether this account can push, whether Pages is enabled. It prints states only. A missing remote, a missing `gh`, no sign-in, no push permission and Pages not enabled each come back with the next step.

Publishing is an external action. Do these in order, and stop for the person's approval first (the per-app approval for submission is separate and unchanged):

1. Show the person the files that will become public and the repository name and visibility. Wait for a yes. Creating a repository or changing its visibility needs its own yes with the exact name.
2. Push the files to the pages repository (browser tool or the person's terminal).
3. In the repository, Settings > Pages: set the publishing source and save. Read the saved state back from the screen.
4. After the delay, run `pages-check --url <https URL>`. Only the host and the state are kept. Then write the URL into the listing text, not into Launch Tower.

Never push, create a repository or enable Pages before the yes in step 1. Do not use a token the person pasted into the chat; ask them to sign in themselves.

## ID rules asked first

Bundle IDs and package names are chosen before any screen is opened, so `start` asks for the ID in its second round and shows the rules for the chosen stores beside it (`id_rules`, from `data/store-id-rules.json`, each tied to the operator's page and the day it was read).

- Apple: only letters, digits, hyphens and periods. An underscore is refused.
- Android: at least two segments, each starting with a letter, only letters, digits and underscores. A hyphen is refused.
- Both stores: use letters and digits only, each segment starting with a letter, so one ID works everywhere.
- Google Play package names are permanent and cannot be reused. Whether Apple lets a Bundle ID change after the app record exists is not confirmed, so decide it as if it cannot.

A rule not yet read from an official page is shown as unconfirmed with the page to read. Launch Tower does not guess a format.

## Listing text: drafting and entering it

`start` records who writes the listing text (a draft by the agent, the person, or later), the languages and an optional tone. It records no text. When a draft was asked for:

1. Read only the app's README, source and existing documents. Write what they show; leave out anything that cannot be confirmed there.
2. Do not put in a price, discount or ranking, another store, another app or another company's service, a feature that is not implemented or a plan for one, emoji, ALL CAPS or decoration.
3. Keep each field within its store limit (the limits in `scripts/metadata-audit.py`: Google Play name 30, short description 80, description 4000; Apple name 30, subtitle 30, keywords 100, promotional text 170, description 4000).
4. Save the draft in the metadata folder and run `python3 scripts/metadata-audit.py <metadata-dir>` (`--platform google` for Google Play). Fix what it reports.
5. Show the draft to the person and wait. It is not approved until they have read it. Only after their yes, type it into the store screen and read the saved result back; publishing needs the usual per-version approval.

## Price and in-app products

Run `play-script <ID>` for the Play app price and `product-script <ID>` for the products of either store. Ask for everything under `decide` at once, then show the person each Product ID and amount and wait for a yes before saving: an ID cannot be changed or reused. Read back the ID, type, price and state. Tax and bank details, agreements, activation and submission stay with the person.
