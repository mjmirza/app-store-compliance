# App Store Compliance, directory build

This folder is the skills only build of the App Store Compliance Playbook. It carries one skill and the reference files that skill reads. It runs no program, installs no hook, and starts no server.

Full playbook, with the automated guard and the audit scripts. https://github.com/mjmirza/app-store-compliance

## What it does

Ask for an app store audit, a pre submission check, or a rejection fix plan. The skill reads your iOS or Android project with the file tools, checks it against the rejection taxonomy and the by app type references, walks the manual checks with you, and ends with a fix plan ranked by severity and a clear verdict.

## Example prompts

- "Audit this iOS app for App Store rejection risks before I submit."
- "Check my Android project against the Google Play policies and rank what to fix."
- "My app was rejected under Guideline 5.1.1. Make a fix plan."
- "Does my subscription paywall show the terms Apple requires?"

## What is inside

- `skills/app-store-compliance/SKILL.md` the skill.
- `data/` the rejection taxonomy and the upcoming deadlines.
- `references/` the rules by category, each with its search pattern, and by app type.
- `docs/` the Apple and Google Play rejection maps, the pre submission checklist, the release review guide, and the mistake patterns. The legal and platform rules, the ruling register, the full deadline record, and the longer guides are read from GitHub when a step needs them.
- `templates/` the review notes template and the manual check record.

This folder is rebuilt from the main repository by `scripts/build-directory-plugin.py`. Edit the sources there, not the copies here.

## Privacy

The skill reads the files of the project you point it at, on your machine, through the tools of the agent you run it in. It sends nothing about you or your app anywhere, collects no data, and reads no credentials. To stay small, the plugin leaves out some long reference documents, such as the full legal layer and the full deadline record. When a step needs one, the skill reads it from this public repository on GitHub. Those requests carry no project data.

## Licence

OpenRoots Agent License 2.3. See `LICENSE.txt` and `NOTICE.txt`. Copyright (c) 2026 Mirza Iqbal.
