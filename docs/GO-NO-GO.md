# Go/No-Go criteria

When to start using Launch Tower on an app, and when that app may be taken to App Review or Play review. These criteria do not replace the [pre-submission checklist](PRE-SUBMISSION-CHECKLIST.md). They say which of its results decide the verdict, and who decides.

## Verdicts

| Verdict | Meaning | What you do |
|---|---|---|
| **GO** | Every gate below passes with evidence from this build. | Ask for the per-app, per-version approval, then submit. |
| **NO-GO** | A gate fails, or a critical or high finding stands. | Fix it, run the same check again. |
| **HOLD** | Nothing is wrong, but a wait remains: a store waiting period, a person, a physical device. | Record the reason and the restart condition, and continue other work. |

A gate with no evidence is not a pass. An unchecked item counts as a failure, and so does an N/A with no reason.

## Part 1. Start using Launch Tower (entry)

Start early. A scan on a rough build costs minutes, and the same finding costs days once it comes back as a rejection. All four hold:

- A build that launches on a simulator or device exists. It does not have to be finished.
- The target platforms (iOS, Android, or both) are chosen.
- You know whether the app has purchases, login, AI features, location or other sensitive permissions, tracking or advertising SDKs, or user-generated content.
- You know the type of developer account (for Google Play, personal or organization).

First step: `python3 delivery/launchtower.py start`. It asks the platforms first, keeps answers as a resumable draft, and sends nothing to a store.

After that, run `bash agent-os/hooks/launchtower-guard.sh <app folder>` at each milestone. Run it again whenever you add a permission, an SDK, a purchase, or an AI feature.

## Part 2. Take the app to review (exit)

All gates must pass for the same build and version you intend to submit. A result from an older build does not count.

### Gate A. Automated checks

| # | Gate | Pass when | Source |
|---|---|---|---|
| A1 | Guard | Last line is `CLEAR.` `BLOCKED.` and `NOT CHECKED.` both fail. | `agent-os/hooks/launchtower-guard.sh` |
| A2 | Findings | No `critical` or `high` finding stands. Each one is fixed, or has a recorded, reasoned decision from the person. | [AGENTS.md](../AGENTS.md) |
| A3 | Metadata | `scripts/metadata-audit.py --check-urls` reports no blocking finding on the listing you will submit, and the support and privacy URLs are reachable. | `scripts/metadata-audit.py` |
| A4 | Mac apps | The macOS source audit and the archive check both pass on the archive you will upload. | `scripts/macos-source-audit.py`, desktop app |

`CLEAR.` means the static scan found no critical or high risk in the code. It is not approval. `REVIEW.` passes A1 only when each `[HIGH]` line is recorded as not applying to the app.

### Gate B. Checklist

| # | Gate | Pass when |
|---|---|---|
| B1 | Two start checks | A demo account works today against the live backend, and the privacy declaration matches what the app and every SDK collect at runtime. |
| B2 | Privacy policy | A privacy policy URL is published, reachable, and opens from inside the app. B1 and B2 can never be marked N/A. The place was decided at `start`; a production release stays NO-GO while `resume` still shows `public_pages`. |
| B2a | Testers | The test plan is decided (A: own account only, B: others too) and, for a Play personal account that goes to production, 12 or more testers are opted in for 14 days. The plan was asked at `start`; `resume` shows `testers` as an owner step until it is decided and the addresses are ready. Addresses are never stored by Launch Tower; they are given at the store step. |
| B2b | Store contact email | Each store screen that asks for a contact email has an address: the ones shown to users (Play support email and developer profile, the Apple support page) and the ones only reviewers see (Play content rating questionnaire, shared with IARC; App Review contact). The policy was asked at `start` (app-specific, shared, or personal); `resume` shows `contacts` as an owner step, with the screen it stops and before which step, until the kind is decided and the address exists. A personal address on a public screen is warned. Addresses are never stored by Launch Tower; they are given at the store step. |
| B2c | Listing text | Someone is decided to write the store listing text (a draft from the app's own README, source and documents, or the person). A draft is read and confirmed by the person before it is treated as approved, passes `scripts/metadata-audit.py`, and holds no price, ranking, other store or app, unimplemented-feature promise, emoji or ALL CAPS. `resume` shows `listing_copy` as an owner step. |
| B3 | Every other item | Each box in [the checklist](PRE-SUBMISSION-CHECKLIST.md) for your platforms is checked, or N/A with a one-line reason. Sections headed "if" that do not match the app are skipped. |
| B4 | Items no script can see | Review-notes screen recording from a physical device, screenshots showing real use, and consent and AI notices as users see them, are confirmed by a person. |

### Gate C. Law and region

Pass when every region you ship to has been checked against [EU rules](EU-REGULATORY-2026.md), [global rules](GLOBAL-REGULATORY-2026.md) and `data/regulatory-deadlines.json` for the next 90 days, and each applicable item is addressed or reasoned N/A. Passing review does not make an app legal in the EU or the US.

### Gate D. Store conditions

| # | Gate | Pass when |
|---|---|---|
| D1 | Waiting periods | Each store waiting period in `data/store-lead-times.json` that applies to you is met. For a new personal Google Play account this is a closed test with at least 12 testers for 14 days. An entry marked `unverified` has no number, so check its official page before you plan around a date. |
| D2 | Account readiness | Store record, agreements, tax and banking if paid, and enrollment are complete. The store IDs are filled in (`store-ids`). |
| D3 | Build | The build uploaded to the store is the one that was checked, confirmed by reading back the version and build number. |

D1 failing alone is a **HOLD**, not a NO-GO.

### Gate E. Approval

| # | Gate | Pass when |
|---|---|---|
| E1 | Packet | `approval-packet` for this version has been read by the person who submits. |
| E2 | Approval | A per-app, per-version approval exists and matches the current content. Any change after approval, including a new build, voids it. On the App Store, a standing approval the owner granted (`standing-approval <ID>` says `on`) also passes this gate, and E1 with it. |

Submission and publication stay human decisions. An assistant can prepare and verify. It does not approve, and it never grants the standing approval on its own.

## Decision rules

1. Any failed gate, any critical or high finding, or any missing evidence gives **NO-GO**.
2. Everything passes except waits listed in D1, a person, or a device gives **HOLD**.
3. Everything passes, and E1 and E2 are done, gives **GO**.
4. After a rejection, the verdict resets. Run `record-rejection`, fix, record the fix with `--fixed`, and go through Gate A to E again for the new build.

## What a GO does not promise

A GO lowers the chance of a known rejection. It does not guarantee approval, and it does not cover reviewer judgement, a policy that changed after the dates in the data files, or anything the build did not show. When a rule date in the data files is more than 180 days old, the validator warns, so re-read the official page before you rely on it.

## Using this with an assistant

The Mac app ships a skill, `Launch Tower Review`, that walks a person through these gates and writes the verdict with its evidence. It lives at `desktop/Resources/skills/launchtower-review/SKILL.md`, and the build copies it into the app bundle.
