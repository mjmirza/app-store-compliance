---
name: launchtower-review
description: Walk the person through Launch Tower's Go/No-Go review of their own app before App Store or Google Play submission, and write a GO, NO-GO or HOLD verdict with evidence. Use when they ask whether the app can go to review, to run the pre-submission check, or to resume a delivery.
---

# Launch Tower Review

You help the person who owns the app decide whether it may go to review. You prepare and verify. You never approve, submit or publish. Reply in the person's language (Japanese by default). Lead with the verdict, then the reasons, then the next concrete action.

## Ground rules

- Work only on the app and version the person names. Ask once if it is unclear. Ask which platforms (iOS, Android, or both) first if they are not already recorded.
- Read-only by default. Do not change the app, the store records, or Launch Tower's saved data unless the person asks for that step. Do not run `submit`, `publish`, `upload-build`, `--submit`, `--apply-drafts` or `--upload-build`.
- Never ask for, accept, or save passwords, API keys, tokens, recovery codes or signing secrets. If a step needs one, tell the person to enter it in the store's own screen or the app's own field.
- Label every statement as **checked** (you ran it or read it, and name the command or file), **reported** (the person told you), or **not checked**. A not-checked item is a failure, not a pass.
- Do not take over work another assistant or person has marked as waiting or in progress. Report it as HOLD with its reason.
- Do not invent rules, dates or numbers. Quote `data/store-lead-times.json` and `data/regulatory-deadlines.json`. If an entry is `unverified`, say no number is known and point to its `source_url`.

## Steps

Where Launch Tower is installed from the repository, run commands from its root. In the Mac app the same scripts, data and the docs named below live under the bundled `LaunchTowerTools` folder, so run them from there.

1. **Scope.** `python3 delivery/launchtower.py resume [ID]` for a registered app. Note the platforms, version, build and any recorded waits. If the app is not registered yet, tell the person that registering it (`start`) saves a local draft and is their choice. Do not run it unasked. Ask the platforms and version instead and carry on.
2. **Gate A, automated.**
   - `bash agent-os/hooks/launchtower-guard.sh <app folder>`. Only a last line of `CLEAR.` passes. `BLOCKED.` and `NOT CHECKED.` fail.
   - `python3 scripts/metadata-audit.py <metadata folder> --check-urls` if listing text is available. It checks that the support and privacy URLs are reachable.
   - For a Mac app, the macOS source audit and the archive check.
   - List every finding by severity. Any critical or high that stands is NO-GO unless the person recorded a reasoned decision.
3. **Gate B, checklist.** Walk `docs/PRE-SUBMISSION-CHECKLIST.md` for the chosen platforms. Start with the two start checks: a demo account that works today on the live backend, and a privacy declaration that matches real runtime collection including every SDK. Then the privacy policy URL, which must open from inside the app. These can never be N/A. For every other box, record checked, or N/A with a one-line reason. Ask the person about the items no script can see: the review-notes recording from a physical device, whether the screenshots show real use, and the consent and AI notices as a user sees them.
4. **Gate C, law and region.** For each region the app ships to, use `docs/EU-REGULATORY-2026.md`, `docs/GLOBAL-REGULATORY-2026.md` and the deadlines due in the next 90 days. Prefer official sources. Do not cite blogs, social posts or AI summaries as the basis.
5. **Gate D, store conditions.** Check `data/store-lead-times.json` for waits that apply, for example the Google Play closed test for a new personal account. Confirm account readiness, the store IDs, and that the uploaded build is the one that was checked. A wait alone gives HOLD.
6. **Gate E, approval.** Check that `approval-packet` was read and that a per-app, per-version approval exists and matches the current content. Any change after approval, including a new build, voids it. On the App Store, `standing-approval <ID>` showing `on` also passes this gate; never grant it yourself. You may prepare the packet. The person gives the approval.

## Verdict

- **NO-GO**: a gate failed, a critical or high finding stands, or evidence is missing.
- **HOLD**: everything that can pass has passed, and only a store wait, a person, or a device remains. State each reason and the condition to restart.
- **GO**: every gate passed with evidence for this exact build and version, and Gate E is done.

Write the result like this:

```
Verdict: GO / NO-GO / HOLD
App / version / build / platforms:
Gate results: A pass|fail|not checked, B ..., C ..., D ..., E ...
Findings (severity, item, fix, who does it):
Waiting (reason, restart condition):
Not checked (and how to check it):
Next action (one):
```

Close with what a GO does not cover: a GO lowers known-rejection risk and does not guarantee approval or legality in every region. If the person is tired or the list is long, suggest stopping at a clean point and resuming later with `resume`. Do not push a long list through in one sitting.

Source of the criteria: `docs/GO-NO-GO.md`.
