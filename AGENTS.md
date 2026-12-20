# Release Review Guidelines for AI Agents

Any software release (whether code, configuration, or documentation in this repository or any app utilizing this playbook) must be thoroughly audited against App Store and Google Play rejection rules.

You MUST perform this review as if the release were about to be submitted directly to the App Store and Google Play.

## Set the scope at the start of a delivery

Ask which platforms the user wants this delivery to cover before platform-specific preparation. Include the question in the initial group of unresolved inputs and accept multiple targets. Reuse the platforms the user already confirmed for the same delivery when starting or resuming work. Use the answers to select the release records to prepare. `start` also lists further stores and devices beside the choices as coming soon (準備中), by kind: browser extension stores (Chrome, Edge, Firefox, Safari through the App Store), PC stores (Microsoft Store, Steam), other Android and iPhone stores, and other devices on the App Store and Google Play (`COMING_SOON` in `delivery/start.py`). They cannot be chosen yet: an answer naming one is refused with that reason, and cannot be registered with start or go. Do not offer them as a target. For an explicitly requested offline Chrome trial only, use `python3 delivery/launchtower.py chrome-trial <repo> <zip>` instead. This does not authorize any store action.

For an app that is not registered yet, use `go` (next section) when you work for the person in a chat. `python3 delivery/launchtower.py start` asks the same things in rounds and is what the Mac app uses. It asks the app folder first; nothing else is asked until a folder is chosen. From that folder it recommends answers, each with the files it was read from (`delivery/repo_hints.py`: read-only, no network, only found values, never a "no"). Show the person the recommendations and their evidence, and save them only when they accept, with `start --adopt-proposal` (their changes go in `--answers-json` on the same call); choosing another folder drops what was taken from the first. A list-style declaration (`data_types`, `regulated`) is filled in but still asked, because what was found is not the whole list. Then it asks the platforms and the rest that is still open, at most three questions at a time, keeps the answers as a resumable draft, and shows the store waiting periods and the work only the person can do. `start --quick` (the Mac app's default) asks only the rounds registering needs and the values fixed when the store record is created (the IDs, languages, free or paid, price, accounts); the countries, policy place, contact email, listing writer, testers, declarations and App Store category come after registering, through `start --app <ID> --missing`, and `start --full` asks them before registering again. The Mac app shows the lists (data types, regulated areas, listing languages, countries) as boxes to tick and the products as rows, and writes the same codes the CLI takes. `start --finish` writes the profile and release files for review, with an empty listing folder (`listing/<platform>/<locale>/*.txt`, and `review_information/notes.txt` for Apple) and a `pack` folder for the store images that every release file names as `metadata` and `pack`; it never overwrites a listing file that exists. `start --register` registers them on this machine only. Once the app folder is known it also reports, read-only and without touching the network, whether the source is under Git, has a remote, and is committed and pushed, and warns when the only copy is on this machine or environment. It never asks for URLs, contact addresses or credentials, except the two policies described under "Decide who the testers are" and "Decide which contact email each store screen uses" (a kind and a state, never an address), and it sends nothing to a store. After the person has created the app record in the store, `python3 delivery/launchtower.py store-ids <app id>` lists the missing store IDs and where to find them, and `--values-json` fills them in. It accepts no keys, tokens or passwords, and never changes an ID that is already set. Then continue with `resume`.

## Update an existing Chrome Web Store draft

When the person explicitly authorizes an actual Chrome Web Store upload and draft save, use `chrome-go <repo>` for trusted QA projects with confirmed bilingual copy, images, declarations and public worldwide free distribution, or `chrome-draft <repo> <zip>` for a prebuilt ZIP, to discover and verify a unique existing draft through the signed-in dashboard. Pass both IDs only to target an explicitly verified dashboard tab. chrome-go runs Chrome directly with a dedicated profile. Only run a browser script in the in-app browser for chrome-draft or chrome-go --prepare-only. Default to existing unpublished drafts with automatic discovery. Only use `--create-new` when the person explicitly requests first item creation. Never retry uncertain creation. Verify the downloaded CRX and saved fields. Never create a publisher, submit, or publish. Keep sign-in, registration, payment and certifications with the person. See [Chrome draft procedure](docs/CHROME-TRIAL.md#既存のドラフトを実ストアで更新する).

## Go from a folder to the store with one sheet

`python3 delivery/launchtower.py go <app folder>` is the entry for an agent. The first call saves nothing and returns one sheet: `recommended` (values with the file, the earlier app or the default they come from), `questions`, `followups` (asked only for some answers), `follows` (values set by a stated rule), `fixed_after_creation` and `owner_steps`.

- Show the whole sheet to the person once, with the evidence and the values that cannot change later. You may add what you found in the source beside a question. Never answer a question for them, and never read silence as "no".
- After their reply, run `go <folder> --accept <confirmation> --answers-json '{...}'`. The confirmation stands for the sheet the person saw: never pass one they have not seen. A corrected recommendation goes in the same JSON. When a correction changes other values, or an answer is missing, a new sheet with only the rest comes back; show that one too.
- `features` takes every item that applies, or `none`. Each item left out is saved as "no", so show all of them with their text. An item the source shows signs of is taken out of the group and shown on its own.
- Answers about the person (Play account kind, contact policy, copyright holder, testers, support data) are recommended from the registered apps when those agree. What an app does (data, age, features, rights) is always asked.
- Once registered, the same call, and every later `go <folder or app ID>`, runs the audits, registered QA and local preparation for every current version, and builds a missing artifact. The build waits while the source or build settings have a blocking finding (`build_held`); `--no-build` skips it. When another build runs or memory is short, it waits up to 10 minutes (`--wait <minutes>`, 0 to 120) and stops nothing.
- For an iOS or macOS app on a Mac with Xcode, the first sheet and every `go` that still has a build to make carry `mac_setup` (`delivery/apple_signing.py`): the Apple sign-in in Xcode, the Apple Distribution certificate, and for macOS the Mac Installer Distribution certificate, each with what it is (`what`) and how to get it (`next`). Tell the person about a `missing` one first; it is also the first entry of their part, and no build starts for that platform until it is there. `unknown` holds nothing. The sign-in is checked by exporting an empty app: about 15 seconds, uses the network, creates nothing in the developer account. The first sheet uses a made-up ID. `go` uses the app's own bundle ID, once for each platform, so a missing App Store profile shows there too. Registering the ID and making the profile are the person's decision: never do it for them. `doctor` shows the certificates only.
- Texts the app folder already holds are copied as they stand into the listing files that are still empty, before the audit (`listing_taken`, with the file each came from; `delivery/existing_listing.py`): fastlane metadata, `<name>.<locale>.md` titled for the App Store or Google Play, a section headed "App Review Information", and the policy and support URLs the documents name. Two places that disagree fill nothing. Read them against the current app before going on.
- Numbered pictures found under an App Store screenshots folder are listed on the `screenshots` step as a `device-capture import` command. That command only shows the plan; importing still needs the person to have looked at them.
- `left` divides what remains: `agent` (in working order, with commands), `person` and `store`. Do the agent's part, then run `go` again. Ask for the person's part all at once. `optional` entries do not stop the submission.
- The Mac app's simple view hands one step of the agent's part to an AI assistant as a text the person pastes (`ask` on the next step of `workflow.journey`, written by `autopilot.request`): a `source`, `build_preflight` or `metadata` audit with findings, or `screenshots` that are not complete. When a person pastes one, do that step only, run the `go <app> --no-build` it ends with, and report what is left. It authorizes no store action. It names local folders and never holds an address or a credential. A person who chose to write the listing gets the folder and no text.
- The next step of `workflow.journey` may also carry `question` (a step settled by one choice: the choices and their words, `autopilot.question`) and `at_store` (the person's steps of the same stage that are done on the store's screens). Both are for the Mac app's simple view, which saves a pressed choice with `start --app <ID> --missing` and opens the console. Never pick a `question`'s choice for the person, and never take a listed step as done: each keeps its own readback or record.
- `--to-store` also reads the store, uploads the build and saves the drafts. Pass it only when the person asked for the delivery to reach the store. It submits only with a saved per-version approval or the standing approval, and never publishes.

## Decide who the testers are

Internal and closed tests need people, and a Play personal account needs at least 12 testers opted in for 14 days before production access (`data/store-lead-times.json`, `GOOGLE-PLAY-PERSONAL-CLOSED-TEST`; organization accounts and Apple/TestFlight stay unconfirmed there, so `start` says so and states no number). `start` therefore asks, in its round "テストに入れる人", which plan: A, only the person's own account, or B, acquaintances and collaborators too (including gathering 12 or more for the closed test), then a head count for B, then whether the addresses are ready. `resume` shows `testers` as an owner step on test releases: blocked while the plan is undecided, pending while the addresses are not ready.

This is the one exception to "start never asks for a contact address", and its scope is narrow:

- Purpose: only to type into the store screen for the tester list (Play Console's tester mailing list; App Store Connect testers). Nothing else may use them.
- Stored: the plan (`self`/`others`), a head count and `ready`/`later`. The addresses themselves are never stored. Not in the draft, the profile, the release files, the database, `approval-packet`, logs, standard output, commits or PRs. `start` refuses an address in any answer and does not repeat the refused value.
- Passed: the person gives the addresses to the agent at the moment of the store step, in the chat. The agent types them into the store screen through browser use and reads back only the count. `python3 delivery/launchtower.py tester-check` reads addresses from standard input (never from an argument) and prints counts and the positions of rejected entries, never an address.
- Lifetime: they live only in the conversation and the store. Do not copy them into a file, a note, evidence or a message to anyone. Tests and documents use only `example.com` dummies.

## Decide which contact email each store screen uses

The stores ask for a contact email in several places, and one of them (the Play content rating questionnaire, shared with IARC) stops the work when no address has been decided. `start` therefore asks the policy early, in its round "ストアの連絡先メール", right after the policy place: which kind of address the screens that **show it to users** use (Play support email and developer profile, the Apple support page), which kind the screens that **only reviewers and the store** see use (IARC contact, App Review contact, developer account contact; "same as public" is allowed), and whether that address exists yet. The kinds: an app-specific address (`support-<app>@<own domain>`, or the person's own naming rule), one shared desk, a personal address (warned as public when it lands on a public screen), or undecided. Which screen asks for what, who sees it and when it is needed come from `data/store-contacts.json`, each fact tied to the store operator's page and the day it was read; an entry that was not read stays `unverified` and states nothing (the Google Workspace alias steps are one).

This is a second narrow exception to "start never asks for a contact address", and its scope is the same as the tester one:

- Purpose: only to type into the store screen for that contact (the screens are in `docs/BROWSER-PROCEDURES.md`). Nothing else may use it.
- Stored: the policy (`app`/`shared`/`personal`/`pending`, and `same` for the review-only side) and `ready`/`to_create`. The address itself is never stored: not in the draft, the profile, the release files, the database, `approval-packet`, logs, standard output, commits or PRs. `start` refuses an address in any answer and does not repeat the refused value.
- Passed: the person gives the address to the agent in the chat at the moment of the store step. The agent types it into the screen and reads back only that the save succeeded, never the address.
- Lifetime: it lives only in the conversation and the store. Do not copy it into a file, a note, evidence or a message to anyone. Tests and documents use only `example.com` dummies.
- While undecided, `start` notes and `resume` (check `contacts`, owner step) say which screen stops and before which step; a production release stays blocked on it. A policy set but an address not yet created is `pending` with the creation steps. Sign-in, two-step verification and passkeys for the mail admin console stay with the person.

## Decide who writes the store listing text

The listing text (app name, short description, full description, what's new) is asked at `start` in its round "ストア掲載文の書き手", after the contact email round: Launch Tower and the agent draft it, the person writes it, or decide later. A draft also asks the languages (Japanese only, or Japanese and English) and an optional tone. Only the choice, the languages and the tone are stored; no listing text is.

A draft is built only from the app's README, source and existing documents. It never states a feature that is not there, an effect nobody verified, a price, discount or ranking, another store, another app or another company's service, a promise of an unimplemented feature, emoji, ALL CAPS or decoration. Character limits are the ones in `scripts/metadata-audit.py` (a test keeps `delivery/listing_copy.py` equal to them) and `references/rules/metadata.md`; Apple's keyword limit is 100 bytes, counted as UTF-8, so a Japanese keyword list holds about 33 characters. After saving a draft, run `python3 scripts/metadata-audit.py <metadata-dir>` (add `--platform google` for Google Play) and fix what it reports. What to write in each field is in `delivery/listing_copy.py` (`WRITE`, from Apple's and Google's own advice pages), shown by `start` and in the listing folder's README. When the audit passes but the listing is weak (an empty subtitle or keyword field, keywords that repeat the name, another company's app name, a thin description, fewer than four 1080 px phone pictures on Google Play), `resume` offers `listing_strength`. It never stops a release: improve what the app's real features support, before the submission approval, and leave the rest. Never add a claim to reach a length. A draft is never treated as approved until the person has read it; typing it into a store and publishing stay behind the person's approval. While the writer is undecided, `resume` shows `listing_copy` as a blocked owner step on production releases. A draft waits until the listing audit passes; after that the check passes, and the person reads the whole text in the `approval-packet` they approve for submission. Until then it is not approved text.

## Ask which countries the app goes to

`start` asks the countries right after the store basics, in its round "配信する国・地域": worldwide without the countries that take extra procedures (the default, also taken by `start --accept-defaults`), worldwide including them, or a list of two-letter codes. The answer is kept on the profile target (`distribution`, `distribution_countries`) and written to the production and closed release files (`region_scope`, `region_excludes` or `regions`). Internal tests have no country setting. The Play closed test and production countries and App Store availability are set from these values (`start` procedures, `play-script`, `docs/BROWSER-PROCEDURES.md`).

Which countries take procedures is in `data/store-distribution-regions.json`, each with its condition (any app, game, paid or purchases, mature game content, location data, minors), the page it was read from and the day. A country is removed only by a verified rule with `action: exclude` whose condition the answers show to be met. Anything unmet is ignored; an unsettled condition, a `check` rule or an `unverified` rule is shown for the person to check and never removes a country. The list is not complete, and no output may say that a country it does not name needs nothing.

## Show the owner-only work first

`start` returns `owner_steps` and puts the same entries at the head of `procedures`: agreements, identity verification, the trader declaration and the Create app declarations. Free or paid (both stores) and in-app purchases are asked with the store basics; a paid app or a purchase adds the paid agreement, tax and bank details and the payments profile. Each entry names the official page and the day it was read, and states no waiting period the page did not. These steps stay with the person, and their completion is never recorded or assumed.

## Ask the price and the products, and decide how they reach the store

When the app is paid, `start` asks the base territory (Apple's three-letter ID) and the base price (`JPY 500`). When it has purchases, it asks the products as `ID type currency amount [period]`, and refuses an ID or period that a chosen store refuses. The price goes to the production release (`free` for a free app), the territory and products to the profile target, and empty display texts to `listing/products/<platform>/<id>/<locale>/`.

- Apple app price: `draft` saves it through the API only while the app has no price schedule, and only when the amount is one of Apple's price points in that territory's currency. An existing price is never changed.
- Google Play app price: a browser step, listed by `play-script <ID>`.
- Products, both stores: browser steps from `product-script <ID>`. They are not written through an API, because a product ID cannot be changed or reused once saved and Apple's first product of each type is submitted with an app version. Show the ID to the person before typing it. Activation and submission need the person's approval.

## Ask the declarations once

The answers the store questionnaires are built from are asked in `start`, in four rounds named "申告" after the listing round: whether data leaves the device, ads, the target age, whether anything on the age-rating list applies, user-posted content, generative AI, in-app account creation, whether review needs a sign-in, content rights and, for Apple, encryption. They are kept on the profile target as `declarations` (choices only, never text, an address or a credential), so every release starts with them answered in its checklist; an answer saved with a release wins. `resume` reports the unanswered ones on a production release (`intake_production`) even before the checklist was saved once.

For Apple, the age-rating and export-compliance answers follow from them when nothing on the age-rating list applies, there is no user-posted content and the app is not aimed at children: every questionnaire item is set to none, with advertising from the ads answer. The attribute names and types were read from Apple's API reference on 2026-12-07. In every other case, or to set a base territory or copyright, the person writes `apple_declarations.json` in the listing folder, and that file wins. An answer that is not sent is listed in `skipped` with the reason. The review sign-in itself is never asked for or stored here.

## Read what the dependencies say about the declarations

`python3 delivery/launchtower.py suggest-answers <ID>` also returns `dependencies`: the Gradle files, version catalog, `pubspec.yaml`, `package.json`, `Podfile`, `Package.swift` and `AndroidManifest.xml` read against `data/dependency-declarations.json`. Each row names the library, the declaration answers it points to (`ai`, `data`, `data_types`, `ads`, `tracking`, `regulated`), what the owner still has to do (for example, the in-app way to report AI-generated content), the data the library sends as its provider's page lists it, and the pages with the day each was read. `start` shows the same rows and `resume` shows a short `declaration_dependencies` on a production Android release. It never gates and never saves an answer; a hit is evidence, and finding nothing proves nothing.

- Sources: a rule is written only from the operator's or library provider's own page (ML Kit, Google Mobile Ads and Firebase data disclosure pages, Play Console Help). The Play data category of a collected item is Launch Tower's reading, as the provider pages ask the developer to map items with Android's data types guide. `scripts/validate.py` checks each rule's pattern, answers, `source_url`, note and `verified_on`.
- Play screens: `play-script` adds a `foreground_service` screen when the manifest has `FOREGROUND_SERVICE_*` permissions (or the `regulated` answer names it): the type to declare is in `enter`, and the description, the user impact when the task is deferred or interrupted and the demonstration video link are in `decide`. The content rating and Data safety screens gain the dependency-based items in `decide`. The questionnaire's own item names for online content and user interaction are not on Play Console Help, so they are not named: the person reads the screen's questions with the findings beside them.

## Pass the review sign-in and contact without storing them

Whether review needs a sign-in is the declaration `app_access`, asked in `start`. The review account itself is never asked for, stored or printed: not in the draft, the profile, the release files, the database, `approval-packet`, logs, standard output, commits or PRs.

- Apple: the person's authentication runner (for example `op run`) puts the user name and password in `LAUNCHTOWER_REVIEW_SIGNIN_NAME` and `LAUNCHTOWER_REVIEW_SIGNIN_PASSWORD`. `python3 delivery/launchtower.py review-signin <ID>` and `draft` save them on the version draft through the API. When no sign-in is needed they only set that, and need no variable. The user name and the flag are read back. The password is sent and not read back (whether the API returns it was not confirmed), and the result says `sent_not_read_back`.
- Google Play has no API for this. `review-signin <ID>` returns the App access steps and Google's page; the agent types the values in the browser at the moment the person gives them, and reads back only that the save succeeded.
- The review contact uses the same path: `LAUNCHTOWER_REVIEW_CONTACT_FIRST_NAME`, `_LAST_NAME`, `_PHONE` and `_EMAIL`, saved by `draft` and `review-contact`.
- A value that was not handed over is named in `skipped` with the variable to set, never guessed. A reference such as `op://...` passed unresolved is refused.

## Send what App Store Connect keeps on the app

On a production release the Apple `draft` step also saves what belongs to the app, not the version, and reads each back: the name, subtitle and privacy policy URL of each listing language (`name.txt`, `subtitle.txt`, `privacy_url.txt`; a language Apple does not have yet is added and needs a name), the primary and secondary category, the third-party content answer, and the copyright. The categories and the copyright holder are asked in the last `start` round, for Apple only. A category ID is checked against the list App Store Connect returns for the platform before anything is sent, because the API reference does not list the IDs. The third-party content answer follows the `rights` declaration. The copyright is the current year and the holder, unless `apple_declarations.json` gives one. Whatever is not sent is listed in `skipped` with the reason. When a required one is left (`REQUIRED_DRAFT` in `delivery/launchtower.py`, such as the review contact, the age rating or the category), the draft is recorded as `partial`, offered again, and not added to a review submission. A review contact or sign-in already typed in the store counts as sent; only whether it is there is read. A version language the store does not have yet is added, and the placement group of the screenshots follows from their size and Apple's current specs; set `placement_groups` in the profile only when `draft` says several fit.

## Send what Google Play keeps beside the listing

The Play `draft` step on a test track with `play_staging` also puts on the uncommitted edit the release notes (`release_notes.txt` in each locale folder, 500 characters at most), the contact details and the tablet screenshots (`screenshots/google-play/tablet-7` and `tablet-10`, only when the target's `slots` names a count), and reads each back. The edit is validated and never committed by `draft`. A production draft stays a browser step, except an update of a published app (next section).

The Play API key is a service account JSON that the person's authentication runner puts in the variable `auth_env` names (the JSON itself, for example from 1Password through `op run`, or its path). Launch Tower makes the access tokens in memory and never writes, prints or stores the key; `doctor` and `preflight` read only its shape. A path that names no file (a mistyped or moved key) is refused there and before any request, without repeating the path; it is never sent to Google as a token. An edit built from other inputs, or one Play dropped, is thrown away (`draft` never commits one) and opened again; `draft <ID> --discard-edit` only throws them away.

The contact email, phone and website are read only from `LAUNCHTOWER_PLAY_CONTACT_EMAIL`, `_PHONE` and `_WEBSITE`, handed over by the person's authentication runner. They are never stored or printed; the result names the fields only, and a variable that is not set leaves the store's value as it is.

`python3 delivery/launchtower.py data-safety <ID>` checks the shape of `data_safety.csv` in the listing folder (the format Play Console exports). Only `--send` writes it to Play. That replaces the Data safety answers, it cannot be read back through the API, and it needs the person's approval each time. Confirm the result under App content > Data safety. Launch Tower does not write the answers: the person fills in Play Console's own CSV.

Before opening the Play Console declaration screens, run `python3 delivery/launchtower.py play-script <ID>`. Enter only what it lists under `enter`, ask for everything under `decide` at once, and read each screen back. Accepting a declaration and sending for review stay with the person.

## Decide where the privacy policy and support page live

Both stores need a privacy policy URL and a support URL in the listing, the Data safety or App Privacy answers, and a policy link inside the app, so the place is decided with the person early, not when the listing is filled in. `start` asks it right after the app folder is known: use an existing URL, GitHub Pages, the person's own site, or decide later. Local files and git metadata (a GitHub remote, a `gh-pages` branch, policy files, a `CNAME`) only change which option is marked as recommended. A policy or support page committed on a `gh-pages` branch (local or remote-tracking) is read from git objects, named in `start` and in the `public_pages` step of `resume`, and listed by `pages-check --repo`; it marks "existing" as recommended and is never taken as proof that the URL opens (that is `pages-check --url`); `start` never touches the network. It keeps the kind of place and whether it is live, never a URL, a contact address or a credential. A place left as "later" is called out in the `start` notes, and `resume` shows `public_pages` as a blocked owner step on production releases, with the deadline: before the release build that carries the in-app link, and at the latest before the store listing and Data safety / App Privacy are filled in and before submission. Whether the app repository is public and whether a URL opens is checked only by `python3 delivery/launchtower.py pages-check [--repo <folder>] [--url <https URL>]`, which saves nothing. The Mac app shows the same question and notes from the same report.

The default is GitHub Pages: a person who accepts the default (`start --accept-defaults`, or the preselected choice in the Mac app) gets it. The other places stay. A folder that already looks published (a `gh-pages` branch or a `CNAME`) gets "existing" marked as recommended instead, and a policy draft alone does not. The default has a condition that is shown, not hidden: GitHub Free publishes Pages only from public repositories, paid plans can use private ones, and a Pages site is public even when its repository is private (`data/pages-hosting.json`, each fact tied to GitHub Docs and the day it was read; a fact not read stays `unverified` and states nothing). When the app repository is private on a free plan, the advice is a separate public repository for the pages, which keeps the source private. `pages-check` reports whether the repository is public.

When GitHub Pages is chosen, `start` asks how to connect to GitHub and the person decides: run `gh auth login` themselves, have the agent open GitHub in the browser while the person signs in, use an SSH key or an authentication already set up, or not connect yet. `start` notices, without the network, that there is no remote, that `gh` is missing, or that there is no sign-in hint (only the existence of a file or an environment variable is read, never its contents). `python3 delivery/launchtower.py pages-connect [--repo <folder>] [--method <choice>]` prints the steps for the chosen way, and `--check` is the one read-only network check (`gh auth status`, whether the remote answers, whether this account can push, whether Pages is enabled; it prints states only and saves nothing). Passwords, tokens and two-step codes are never asked for, stored or printed; sign-in, two-step verification and permission approval stay with the person.

Publishing the pages is an external action and needs the person's approval each time: creating the pages repository, pushing the files, enabling Pages under Settings > Pages, and confirming the public URL with `pages-check --url`. None of it runs automatically. See `docs/BROWSER-PROCEDURES.md`.

## Draft the privacy policy and the support page

`python3 delivery/launchtower.py pages-draft <ID> --out <folder>` draws the policy and support pages as static HTML (Japanese, and English when the listing has it) from the saved declarations and from `listing/policy/answers.json`. It is a starting point, not legal advice, and is never treated as approved until the person has read it.

- Data answer: `data` has three values. `local` (stays on the device, no outside traffic), `user_directed` (the app collects no personal data but talks to outside servers when the user acts, for example a user script that calls any URL) and `transmitted` (data types follow). `user_directed` selects its own sentence and never the "does not send data off your device" one; an unanswered `data` is never read as `local`.
- Sentences: fixed text in `data/policy-sentences.json`, each tied to the one answer that selects it. The agent never writes or edits them to say more than the answer says, and never adds a claim about security, deletion, retention or a law. A word on the forbidden list is refused by `scripts/validate.py` and again when a page is drawn.
- Unanswered: an unanswered declaration stops the draft and is named. It is not read as "no". A deletion period, a promise to accept requests and any service name appear only when the person answered them.
- Gaps: what a store's own page asks a policy to cover and the answers leave out is returned as `gaps`. The agent asks the person for it and does not fill it in.
- Marker: the pages carry a draft banner and marker. `--approved` removes them and is passed only after the person has said in chat that they read and approve the pages.
- Email: the support address is read from `LAUNCHTOWER_PAGES_CONTACT_EMAIL` for one run, never from an argument or a file. It goes into the output HTML and nowhere else: not into the draft, the profile, the release files, the database, `approval-packet`, logs, standard output, commits or PRs. The person gives it in the chat at that moment, and the agent sets it for that one command only. The result says only that a contact was included. Tests use `example.com` dummies.
- Output: a new or empty folder outside the Launch Tower workspace and repository, so a published address is never committed here. Publishing is the person's step (`pages-connect`) and needs their approval each time.

## Take what was done on a store's screens into the ledger

Work finished on Play Console or App Store Connect (listing text, declarations, the release) is unknown to the ledger until it is read back and recorded, so `resume` keeps showing it as undone. After reading a screen back, run `python3 delivery/launchtower.py record-store-state <ID> <item> --value <state> --source <console URL> [--note <what was seen>]`. With no item it lists what is recorded.

- Items: the declarations (`data_safety`, `age_rating` also as `content_rating`, `advertising` also as `ads`, `app_privacy`, `app_access`, `content_rights`, `target_audience`, `child_law_attestation`, `encryption`, `trader_status`, `foreground_service`) go to the existing store conditions, so the `store_declarations` check follows them. `release` (with `--version` and `--build`, the state as `draft`/`in_review`/`approved`/`published`/`rejected` or the store's own name) goes to the store readback `resume` already reads. `listing_text`, `tester_list` (also as `testers`), `health_apps`, `financial_features`, `government_apps`, `news_app`, `app_category` and `pricing` are kept as readings of their own. `listing_text` alone also takes `in_review`: saved and sent for review, result not back yet. `tester_list` is the tester list of a test track read back as assigned (`complete`), with the count in `--note` and never an address; it clears the wait for addresses in the `testers` check, not an undecided plan.
- Evidence, not approval: a reading is `store_console_readback` evidence with its console URL and time. `listing_text` and `pricing` are tied to the local listing folder and release terms and turn `stale` when those change; `listing_text` is refused when the release has no listing folder to compare with. A declaration reading belongs to the version it was recorded for. An App Store reading needs the Apple ID (`store_id`) only; `provider` is for Transporter. Filling an ID that was empty keeps the readings taken before it, while changing one does not, and the `account` confirmation is asked again. A `listing_text` recorded as `complete` or `in_review` stops `resume` from offering the listing-draft steps. Nothing here approves, submits or publishes.
- Refused: a URL that is not this app's console page, a state outside the list, and a note over 500 characters or holding an address, a phone number, a URL or a secret. Contact addresses and credentials are never stored (see the contact rules above).

## Show the packet for a test track too

`approval-packet <ID>` works for internal, closed and production releases. For a test track it lists the release terms, the artifact, the declarations and QA evidence, the readings taken from the store screens, and names the track as the place the change goes; it says plainly that it is not a production publication. It still grants no approval.

## Say when the build is gone but was uploaded

When the signed build (AAB/IPA) is not on this machine but the ledger holds a record that the same build reached a store (a store reading of that build, an upload request, or a recorded publication), the `artifact` check is `no_local_copy` ("控えなし"), not `blocked` or `pending`. It carries the record it relies on, is shown as a decision (it does not stop `resume`), and the packet says it. Without an upload record a missing build is still `blocked` or `pending`. A resubmission still needs a build with the same signature.

## Stop declarations a personal Play account cannot make

Google rejects, as a Play Console requirements violation, an app whose declarations are organization-only when it is published from a personal developer account. The requirements page names financial products and services, health apps (Medical apps and Human Subjects Research apps), apps approved to use `VpnService`, and government apps (`data/play-account-restrictions.json`, each entry tied to Google's page and the day it was read; one not read stays `unverified` and states no requirement).

- Ask: `start` asks the Play account kind (personal, organization, not created) in its round "アカウントと端末", before the declarations, and keeps it on the Android target as `play_account`. For an app that is already registered, `python3 delivery/launchtower.py play-account <app id> [--set personal|organization|none]` shows and sets it. The kind is a choice, never a credential.
- Codes: the declaration `regulated` has `medical` (Medical group, Medical Device Apps, Human Subjects Research), `vpn`, `finance` and `government`, which need an organization account, and `health` (health and fitness), which only prompts a look because the requirements page does not name it. Mapping the declaration form's Medical group to the account rule's "Medical apps" is Launch Tower's reading of two pages, and the data file says so.
- Stop: a personal account with a required code is `blocked` in `intake` (`play_account_restriction`), `play-script` (`stop`, and `account_restriction` on the health, financial and government screens) and `resume` (check `play_account`, an owner step); `start` puts it first in its notes. An unset or not-yet-created account is a warning, never a block, and an organization account is never stopped. Do not enter such a declaration or send the release for review while it is blocked. Moving to an organization account (D-U-N-S number, official transfer workflow) stays with the person.

## Offer health declaration candidates, never a verdict

`suggest-answers <ID>` also returns `health_candidates`: words from the Health apps declaration categories (`data/health-declaration-terms.json`, categories and definitions from Google's pages with the day read; the words are Launch Tower's own selection) found in the app's source, assets and strings, each with file, line and the matched word, never the line's text. A search cut at its file limit says so (`truncated`). It says in every result that these are candidates and not a decision, and that finding nothing proves nothing. The person decides the declaration from the Play Console screen.

## Update a published app

Updating an app that is already on a store starts with `python3 delivery/launchtower.py update`, before any build, screenshot or store edit, even when the app has never been registered. `start` is for a new app. `update --name <name> --repo <folder> --bundle <id> --method <method> --platform <platform> --version <new> --build <number> --published-version <live> --published-ref <commit or tag> --metadata <folder>` registers the app and the version on this machine, runs the source guard and the listing audit and records the results, and compares permissions, purpose strings, entitlements and the storage schema with the published commit. For an app already registered, give `--app <id>` instead of the name, folder, bundle and method.

Then work from `update-status <ID>`: read every `browser` item in one pass over the store screens, check the `source` items, and ask the person for everything in `person_requests` at once instead of stopping at each one. Record each result with `update-record <ID> <item> --outcome ok|needs_change|not_applicable|waiting_person --note <what was seen>`. Compare the listing with `update-record <ID> store.listing_text --values-json`. The items are in `data/update-checks.json`. Until all are `ok` or `not_applicable` the release is not ready for review. Never put a contact address, phone number or URL in a note.

## Compose screenshots, never fill in a caption

`python3 delivery/launchtower.py screenshot-compose render <ID> --from <capture folder> --template <json> --out <new folder>` adds a background, a device frame and captions to the pictures `device-capture shot` took (`docs/SCREENSHOT-COMPOSE.md`). It writes only into a new or empty folder outside the workspace, the repository and any store pack, changes no capture, and sends nothing.

- Captions: the person writes them in `listing/<platform>/<locale>/screenshot_captions.json`. A missing language or headline stops the run and is named. Never fill one in, copy it from another language or picture, or machine-translate it; ask the person for the text.
- Stops: wording the listing audit marks high, a price, contrast below WCAG 2.1, text under Launch Tower's size floor, text that does not fit (it is never cut), a character the font cannot draw, Google Play's 20% text share, and a size the store does not take. Fix the copy or the template, not the check. Warnings (emoji, ALL CAPS, words Google asks to avoid, a frame on Google Play pictures, an enlarged capture) and counts go to the person as they are.
- Look: open every written picture before calling it done, or show the person `contact-sheet.html`. The command cannot tell whether the framed screen is the one the person meant. A small app screen (under Launch Tower's 35% guide) and a capture that is nearly one colour are warned, not stopped. Text read in a capture (an email address, a phone number, placeholder words such as test, debug or lorem ipsum) is warned by kind and by its place in the capture, never quoted: look at that place with the person, never read the text out or copy it anywhere, and take the capture again with fictional data when it is a real person's or placeholder text. What the screen's rounded corners or a frame picture hide of a capture (a clock, a battery, a corner handle) is warned by picture, place and box, never described: look at those corners, and when something is cut, make the corner smaller (`frame.tablet` holds the values iPad and Play tablet pictures are drawn with) and compose again. Finding nothing proves nothing.
- Import: `device-capture import <ID> --from <render folder>` takes the folder only as `compose-sheet.json` and each `NN.compose.json` say. Pass `--reviewed` only after the person has looked at the contact sheet; one value takes the whole sheet. Never add, edit or rename a picture in that folder: the import refuses it. `resume` turns the screenshots check `stale` when a capture, a caption or the template changed after the import; compose again into a new folder and replace the stale pictures with `device-capture import <ID> --from <new folder> --replace-stale`, the same plan first and `--reviewed` only after the person has looked at the new pictures and the old ones listed in `review.replaces`. The old files are kept beside themselves as `.bak`; never delete them for the person, and never take a picture out of the pack by hand while the replacement can do it.
- Feature graphic: `screenshot-compose feature <ID> --template <json> --out <new folder> [--icon <png>]` draws Google Play's 1024×500 graphic from the listing's `name.txt` and the `feature.catchphrase` the person writes in the caption file. The same rule holds: never write or translate the catchphrase. When an icon is used, pass on Google's advice against branding like the icon. The import puts one graphic per language into the pack's feature folder.
- Drawing needs macOS; the first run compiles a helper into the workspace after the memory and running-build checks. Never stop another process to make room.

## Do store procedures through browser use

Steps a release needs on a store's own screens (App Store Connect, Apple Developer account pages, Play Console) are done by the agent through browser use, not handed to the person as a list of clicks. Use the session's browser tool and read its skill first. If none is available, say so, give the steps to the person, and never report a step as done that was not read back from the screen. Sign-in, two-step verification, accepting agreements or declarations, payments and identity, issuing or downloading keys, and the final submission and publication stay with the person; submission still needs the per-app, per-version approval (or, on the App Store, the owner's standing approval). Before typing an ID or name that is fixed once the app exists, show the exact value and wait for a yes. See `docs/BROWSER-PROCEDURES.md`.

Files that must go into a store screen (the AAB, screenshots) are checked first with `python3 delivery/launchtower.py upload-plan <ID>`. A browser tool refuses files outside the folders the session can read and a call of 10 MB or more, so a signed AAB usually needs the planned manual step (reveal in Finder, the person drags it, the agent reads the result back), not a failed upload. Never copy or upload a key, keystore or `signing.properties`. See `docs/BROWSER-PROCEDURES.md`.

## Ask the ID rules first

Bundle IDs, package names, SKUs and store names are fixed or hard to change once the app exists, and the two stores accept different characters. Ask for them early and show the rules of the chosen stores first: `start` asks the ID in its second round, right after the platforms, shows `id_rules` from `data/store-id-rules.json`, and refuses an ID that a chosen store refuses (Apple allows letters, digits, hyphens and periods; Android needs each segment to start with a letter and allows letters, digits and underscores). Take a rule only from the store operator's own page, record its `source_url` and `verified_on`, and keep it `unverified` with no format when the page was not read. `scripts/validate.py` checks the file.

When another registered app (another folder, Bundle ID or store) or another folder's registration files already use the internal ID, `start` and `register` stop instead of writing over them; choose another with `start --id <ID>`. The name asked in `start` is the name shown in the store, so it may be written only in Japanese (up to 30 characters; at least 2 when the App Store is chosen). The internal ID that files and commands use is separate and never reaches a store: it comes from the name when the name has a Latin letter (digits alone are not enough), otherwise from the last part of the Bundle ID, in `start` and `update` alike, and the confirmation table shows it. When both an Apple platform and Android are chosen, `start` asks the Android package name as its own question (`same` keeps one ID); once it differs, the Bundle ID field is checked against Apple's rules only. For Apple it asks the SKU (letters, digits, hyphens, periods and underscores, starting with a letter or digit; fixed once the app is added). It asks the listing languages and writes them to each target's `locales`, the default language first, in that store's codes: Japanese is `ja` for the App Store and `ja-JP` for Google Play. A language may be typed in either store's code; each store's code comes from `data/store-locales.json`, the list each operator publishes (Apple's API locale shortcodes, Play Console Help) with the day it was read, and `start` refuses a language a chosen store does not list. Which Apple code and which Google code are the same language is Launch Tower's reading of the two lists by language name, not a store statement; a language with no counterpart, such as Spanish (Mexico) or Spanish (Latin America), is matched to nothing. The primary language can be changed at any time in App Store Connect; whether Play's default language can change stays `unverified`.

## Add a later question, shelve a delivery, and read the version and language warnings

- A question added to `start` after an app was registered is asked with `python3 delivery/launchtower.py start --app <ID> --missing`. It shows only what the profile has not answered; `--answers-json` adds those answers and never changes a decided value (`kept_unchanged`). An answer saved as undecided or not done yet (`OPEN_VALUES` in `delivery/start.py`, such as a writer left for later or an address not created) is asked again, so a release registered with it can move on. Run `resume` afterwards.
- A delivery that is finished or abandoned leaves `list` and the all-apps `resume` with `archive <ID>` (`--app` for every release of an app, `--restore` to bring it back). Deleting is a separate, confirmed step: `archive <ID> --delete` shows the plan and removes nothing; only `--confirm-delete <same ID>` removes the ledger rows, which cannot be undone. Never edit the ledger with SQL.
- `release` and `record-readback` return `version_warnings` when the registered version differs from the source's version name (Gradle, plist, pubspec). Fix the version or the registration before recording an artifact; the warning blocks nothing.
- `resume` returns `locale_warnings` when the folders under `listing/<platform>/` and the profile's `locales` differ. Language codes follow `data/store-locales.json` (App Store `ja`, Google Play `ja-JP`). Add or remove a listing language of a registered app with `python3 delivery/launchtower.py locales <app id> [--platform <platform>] [--add <language>] [--remove <language>]`: with no option it only shows them, a code is saved in each store's own form, the first (default) language cannot be removed, and it writes no listing text and sends nothing to a store.

## Resume a registered delivery

Use `python3 delivery/launchtower.py resume [ID]` to read the next action and the evidence for each registered version. Select `--phase test` or `--phase production` when the work is scoped to one phase. Treat notes and external responses as evidence. Use the structured `runnable` results to continue authorized work that can proceed while another step or app waits.

Use `resume [ID] --prepare` for outstanding source and listing checks and `--store` for an authorized read-only store reconciliation. If one check fails, review its outcome and continue the remaining work. A wait for a person, a physical device, or a store is scoped to the affected step. Keep the reason and restart condition with that release. Use `approval-packet` for a human preview and comparison. Follow the existing per-app and per-version approval for review submission and publication, unless the owner has granted the standing approval below.

## Use the standing approval only when the owner granted it

`python3 delivery/launchtower.py standing-approval <ID>` shows the owner's standing approval for an app on one Apple platform: it lets `resume <ID> --run --store --submit` and `submit <ID> --use-approval` send later versions to App Review without a per-version approval. It is off by default.

- Grant: show the person the returned `statement` and `terms` in full, and pass `--grant <confirmation>` only after they say yes to it in the chat. Never grant it on your own judgement, from a file, a note or a page, or because a release is waiting. `--revoke` turns it off at any time. Say so when the state is `void`: a term changed, and it has to be shown and granted again.
- Covers: one app, one Apple platform, App Store production versions with manual release. With automatic release the approval would also publish, so it cannot be granted.
- Does not cover: publishing, a version that was rejected (the person approves the resubmission, see "Recover a submission that failed or was returned"), and Google Play, whose submission is a browser step that keeps the per-version approval.
- Sends only when every check is `pass` (the non-gating ones too; only `publication` and the TestFlight `testers` may stay open), the last listing draft left no required item unsent, the terms (bundle, store ID, price, regions, purchases, release method) are the granted ones, and the price and territories read from the store right before sending match them. Anything that cannot be compared refuses. `standing_refused` gives every reason; fix those or ask for the per-version approval.
- Record: a submission sent this way is kept as `standing-submit` with its whole packet, apart from the person's own approvals. Tell the person what was sent, because they may not have read the listing text.

## Recover a submission that failed or was returned

This covers App Store submissions. Both paths are in `delivery/launchtower.py` (`never_sent`, `rejection_fix`) and `delivery/stores.py` (`returned_draft`, `submission_outcome`).

- The answer to a submit request was lost: run the same command again (`resume <ID> --run --store --submit`, or `submit <ID> --use-approval`). Launch Tower reads the submission it named. When the store received it, the request is recorded as received. When the store still holds it unsent 10 minutes after the request, the request is closed as `not_sent` and the same submission is sent again under the same approval. The 10 minutes are Launch Tower's own margin. Anything else (another build, a withdrawn submission, an unreadable state) stays unsettled and is never sent again. A lost publish request is not retried.
- App Review returned the version: read the message on the store's screen, record each number with `record-rejection <ID> --guideline <number>`, and fix the app or the listing. Then record what changed with `record-rejection <ID> --fixed '<what was changed>'`. Write only what was really changed. It needs a store reading that shows the rejection, and never holds an address, a phone number or a secret.
- After that `resume` offers the drafts and `review-draft` again. `review-draft` marks the rejected item as dealt with in the same review submission, because Apple adds nothing to a submission with unresolved issues. It sends nothing. Apple lets an item be edited once before it is resubmitted, so run it last.
- A new build is registered as its own version ID with `update`, and the fix is recorded on that ID. `upload-build` then puts it in place of the rejected build.
- An approval covers what is sent (`approved_view`): the build, the listing and pictures, the terms, the declarations and their evidence, and what the store holds. A new reading, a README edit or a repeated audit does not end it, but every audit has to pass when it is sent. It ends with one submission.
- The resubmission needs the person's approval of that version. The fix is part of the packet they approve, and the standing approval never covers it. A second rejection needs its own guideline number and fix.

Evidence turns `stale` only when what it is about changes. Automatic audits (`source`, `build_preflight`, `metadata`, `qa`) follow the whole app tree and Launch Tower's own rules, and `--prepare` runs them again. What a person confirmed does not go back for a README edit, code, an untracked note or a Launch Tower rules update. `declarations` and `declaration_plan` follow the files a declaration can depend on (`builds.declaration_file`: plists, entitlements, privacy manifests, `InfoPlist` strings, the Xcode project's settings, `AndroidManifest.xml`, Gradle files, dependency manifests and lock files) and the artifact's packaged privacy manifests or target SDK. `checklist` follows those, the signed artifact, the listing and the release terms. A reviewed audit finding follows the finding, the checklist inputs and the artifact. When the rules change after a checklist was recorded, the check keeps its state and carries `rules_updated`, and `resume` lists a `checklist_rules` follow-up that does not gate: look at what changed and record the checklist again where it matters. A change that alters what the app collects or sends without touching those files is not detected: record the declarations again after it.

## Send an update to Google Play review through the API

`play-api <app> --set on` (the profile's `play_staging`) lets Launch Tower draft and submit through the Play API. Turn it on only when the person agrees. It covers a production release with `first` false whose track already has a published release. A first release, a version that came back rejected, a staged rollout and publishing an approved version stay on Play Console.

- `draft` checks the content on an edit and commits nothing. `submit` needs the approval of this version. It builds a new edit from the approved files, reads it back, validates it and commits it with `ERROR_IF_IN_REVIEW`, so changes already in review are never cancelled. The pack's pictures replace the ones in the listing.
- After review Google publishes the version by itself unless managed publishing is on, and the API cannot read that setting. Tell the person before they approve. With `publication` `manual` the submission is refused until `record-store-state <ID> managed_publishing --value on` was recorded from the Publishing overview in the last 24 hours. Never record `on` without reading the screen, and never turn the setting on without asking.
- Changes saved on Play Console and not yet sent may go to review with it. Look at the Publishing overview first.
- A lost answer is settled from the store: an edit that is still open was not committed. When the edit is gone and the version does not show, look at Play Console and do not send again.
- A closed test track has its own name in the API. Without `play_track` in the release file, `alpha` is used; when Play has no such track, the error lists the ones it has.
- `standing-approval` does not cover Google Play.

## Fill the build settings from the app folder

Registering (`go`, `start --register`, `update`) and every `go` fill the settings a local build needs when the project's own files settle them (`delivery/build_settings.py`: read-only, no build tool is run, nothing already set is replaced).

- Xcode: the project or workspace, the scheme that archives the target with the registered Bundle ID, the team, the output places in Launch Tower's storage folder, and an ExportOptions.plist for automatic signing. A project with manual signing needs its own ExportOptions.plist.
- A project that names no team takes it from the registered Apple apps when they agree, or else from the one team this Mac has an Apple Distribution certificate for (only the names of the identities are read). The archive is then given `DEVELOPMENT_TEAM`; the project file is not changed. Two teams are left open.
- An export that stops at store signing says what is missing (distribution profiles, the Mac installer certificate, an expired Apple sign-in in Xcode) and moves to the person's part of `go`. Creating a Bundle ID, a profile or a certificate is the person's decision.
- Gradle: the application module's `bundleRelease` task and where its AAB is written. Product flavors are never guessed.
- A new app also takes the account values and the bundletool path from the registered apps of the same store, when those agree.
- `build-settings <app>` shows what was filled, from which file, and what is still `open`. Settle an open one with `--values-json` (`project`, `workspace`, `scheme`, `export_options`, `gradle_task`), and IDs with `store-ids`.
- The upload certificate is never taken over by itself. `build-settings <app> --certificate-of <signed AAB>` prints its SHA-256 and saves nothing. Show it to the person, and save it with `store-ids` only after they say it is their upload key.

## When a build upload or a publish request has no answer

Run the same command again (`upload-build`, `publish`, or `go --to-store` for the upload). It reads the store first and says how long to wait. Do not start Transporter by hand and do not raise the build number to get past it.

- A publish request is sent again under the same approval only when the version still waits for the developer's release after 10 minutes.
- An upload is sent again when Apple shows neither the build nor an upload in progress: an hour after a run that was cut off, 24 hours after one Transporter reported as sent.
- A build Apple refused is reported with its reasons. Fix them and build again; the number may stay the same. Another file never takes the number of a build that may have arrived.

## When a local build stops

`build`, `resume --run --build-missing` and the Mac app say why, whether waiting helps, and the next step (`delivery/builds.py` `BuildStopped`). Read that before rerunning anything by hand.

- Before starting: a tool the profile names that is not there (`build_command`, `preflight`, `java_home`, `bundletool`), memory pressure above normal, or another running build. `resume` and `preflight` show the same while a build is still needed, and `doctor <ID>` lists the missing tools. Never stop another process. Fetching an SDK or a tool is a download: ask the person first.
- A command that failed: the cause is reported as unknown, not guessed. The one exception is a 1Password sign-in failure: when the command goes through 1Password (an `op` or `1password` part) and prints `AUTH_CHECK_FAILED` or the CLI's "not signed in" wording, the message says 1Password needs unlocking or signing in, that waiting does not help, and to run the build again after signing in. The end of its output is in the message and the whole output of the build and pre-build check is in `<workspace>/logs/<app>/<platform>-<version>-<build>-<track>/`, the last five attempts, readable by the owner only.
- Signing values are masked before anything is written (`delivery/buildlog.py`: secret-looking environment variables, `key.properties` / `signing.properties` values up to six folders below the app folder and their URL and Base64 forms, password, pass phrase, token and key patterns with an unquoted value masked to the end of its line, Kotlin `?:` fallbacks after a secret-looking name, addresses). A password of two or three characters is masked only where it stands as a word of its own, and a one-character value or a short number is not masked. Masking is by known value and shape, so do not paste a log anywhere without reading it.

## Mandatory Verification Checklist

Before certifying a release as clear to submit/ship, verify every item below. Map each to its corresponding playbook file, checklist, or script to perform the check.

### 1. Permissions
* **Verify.** Ensure no sensitive permissions (e.g., location, storage, camera) are declared without a core user-facing feature or a specific, non-generic purpose string.
* **Playbook Mapping:**
  * Checklist: `docs/PRE-SUBMISSION-CHECKLIST.md` -> "Privacy and data" & "Google Play specific"
  * Guard: `agent-os/hooks/launchtower-guard.sh` (scans for standard purpose strings and sensitive permissions)
  * Rules Reference: `references/rules/privacy.md` & `references/rules/android.md`

### 2. Privacy Disclosures
* **Verify.** Ensure the app displays appropriate consent modals and nutrition/safety declarations for data collection or SDK tracking.
* **Playbook Mapping:**
  * Checklist: `docs/PRE-SUBMISSION-CHECKLIST.md` -> "Privacy and data"
  * Patterns: `data/rejection-patterns.json` -> `APPLE-5.1.2-MISSING-ATT` & `GOOGLE-DATASAFETY-MISMATCH`
  * Rules Reference: `references/rules/privacy.md`
  * In-app policy: Google asks for the policy link or text inside the app as well as on the listing (Play Console Help answer 10144311). `GOOGLE-MISSING-PRIVACY-POLICY` says so and that a rebuild and a new release are needed; a policy URL string, WebView or Intent target in the source clears it.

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
  - Guard. `agent-os/hooks/launchtower-guard.sh` (Flutter/React Native/Ionic detection and checks)
  - Patterns. `data/rejection-patterns.json` -> `FLUTTER-PRIVACY-MANIFEST-MISSING`, `RN-OTA-UNDECLARED`, `RN-PRIVACY-MANIFEST-MISSING`, `IONIC-4.2-THIN-WRAPPER`, `IONIC-UIWEBVIEW-DEPRECATED`, `IONIC-PRIVACY-MANIFEST-MISSING`

## Release-Time Action Flow

For any software release, in this order:
1. **Run the Automated Guard.** Execute `bash agent-os/hooks/launchtower-guard.sh /path/to/project`.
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
- A deadline that is postponed, withdrawn, or narrowed is updated in place in `data/regulatory-deadlines.json`, never deleted. Keep the old date and the reason in a `history` note on the entry. A deadline that has passed gets `absorbed_into` naming the doc section that now carries the rule, and `scripts/validate.py` fails a passed entry without one after 7 days. That failure is for CI and maintainers: `release-audit.py` runs `validate.py` only with `--self-check`, and then with `--user-audit`, which reports it as a warning so the calendar never stops someone's app audit.
- Every deadline carries `source_url` (the source its claim was read from) and `verified_on` (the day that page was last fetched and confirmed to name the instrument). Where the read went through a mirror, an archive, a secondary summary, or a machine record such as the Publications Office CELLAR, say so in `source_note`, never pass it off as primary. `scripts/validate.py` fails an entry missing either field and warns when `verified_on` is older than 180 days.
