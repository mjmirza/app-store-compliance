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
4. Before typing a value that is fixed for good once the app exists (Bundle ID, package name, SKU, the first app name), show the exact value to the person and wait for a yes. `start` shows the ID rules first, and refuses an ID the chosen store refuses.
5. After a step, read the result back from the screen and keep it as evidence (`record-readback`, `store-ids`). A step that was not read back is not done.

## What stays with the person

| Step | Why |
|---|---|
| Sign-in, two-step verification, CAPTCHA | The agent never holds or types these |
| Accepting an agreement, a declaration or a store's terms | A legal act of the account holder. Apple does not let an app be added until the Account Holder signs the latest agreement |
| Enrolling, paying, tax, identity checks | Money and identity |
| Issuing and downloading an API key or signing key | The secret is shown once. The person saves it in the key folder and never pastes it into chat, a file in the repository, or a note |
| Recruiting the 12 testers for a personal Play account | People, not screens |
| Submitting for review and publishing | Only after `approval-packet` is previewed and the person approves that app and version |

## What the agent does through the browser

The list below is what `start` prints as `procedures`, each with the store page it follows. It is a map of the work, not a recording of the screens: store screens change, so rule 3 applies every time.

| Store | Step | Official page |
|---|---|---|
| Apple | Register an Explicit App ID when it is needed (Account Holder or Admin role) | [Register an App ID](https://developer.apple.com/help/account/identifiers/register-an-app-id) |
| Apple | Create the app record: platforms, name, primary language, Bundle ID, SKU, user access | [Add a new app](https://developer.apple.com/help/app-store-connect/create-an-app-record/add-a-new-app) |
| Google Play | Create the app: name, package name, default language, app or game, free or paid | [Create and set up your app](https://support.google.com/googleplay/android-developer/answer/9859152) |
| Both | The remaining listing and declaration inputs a review needs, one item at a time as `resume` names them | the page named by that item |

## ID rules asked first

Bundle IDs and package names are chosen before any screen is opened, so `start` asks for the ID in its second round and shows the rules for the chosen stores beside it (`id_rules`, from `data/store-id-rules.json`, each tied to the operator's page and the day it was read).

- Apple: only letters, digits, hyphens and periods. An underscore is refused.
- Android: at least two segments, each starting with a letter, only letters, digits and underscores. A hyphen is refused.
- Both stores: use letters and digits only, each segment starting with a letter, so one ID works everywhere.
- Google Play package names are permanent and cannot be reused. Whether Apple lets a Bundle ID change after the app record exists is not confirmed, so decide it as if it cannot.

A rule not yet read from an official page is shown as unconfirmed with the page to read. StoreGate does not guess a format.
