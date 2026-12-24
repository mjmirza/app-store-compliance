#!/usr/bin/env python3
"""Validates patterns/recipes/deadlines data files for CI. Exit 0 on
pass, 1 on error; see README.md and AGENTS.md for the check list."""

import json
import os
import re
import sys
import datetime
from urllib.parse import urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATTERNS = os.path.join(ROOT, "data", "rejection-patterns.json")
RECIPES = os.path.join(ROOT, "data", "detection-recipes.json")
DEADLINES = os.environ.get(
    "DEADLINES_FILE", os.path.join(ROOT, "data", "regulatory-deadlines.json")
)
# a passed deadline with no absorbed_into is a warning for this many days, then an error
PASSED_GRACE_DAYS = 7
# day_announced false marks a reminder date, because the source names only a month or a season. It gets longer.
UNANNOUNCED_GRACE_DAYS = 90
# a source read longer ago than this is flagged for a re-read (#661)
SOURCE_STALE_DAYS = 180

REQUIRED_PATTERN = [
    "id",
    "platform",
    "guideline",
    "title",
    "severity",
    "detection",
    "fix",
    "added",
    "last_changed",
]
SEVERITIES = {"critical", "high", "medium", "low"}
PLATFORMS = {"apple", "google", "both", "web"}

REQUIRED_DEADLINE = [
    "id",
    "jurisdiction",
    "law",
    "requirement",
    "effective_date",
    "grace_period",
    "mandatory_date",
    "enforcement_date",
    "affected_repository_sections",
    "priority",
    "source_url",
    "verified_on",
]

errors = []
warnings = []


def validate_date(date_str, field_name, item_id):
    try:
        datetime.datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        errors.append(
            f"deadline '{item_id}' has invalid {field_name} '{date_str}', must be YYYY-MM-DD format"
        )


def parse_day(value):
    try:
        return datetime.datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


SECTION_PATH = re.compile(
    r"(?:docs|references|data|scripts|agent-os|templates)/[A-Za-z0-9_./-]+\.(?:md|json|py|sh)"
)


def validate_section_paths(d, did):
    """Every file named in affected_repository_sections must exist in the repo."""
    for path in SECTION_PATH.findall(str(d.get("affected_repository_sections") or "")):
        if not os.path.exists(os.path.join(ROOT, path)):
            errors.append(f"deadline '{did}' points at {path}, which does not exist")


def validate_provenance(d, did, today):
    """Every deadline names its source and the day it was last read (#661)."""
    url = str(d.get("source_url") or "").strip()
    try:
        parts = urlsplit(url)
        web_address = (
            parts.scheme in {"http", "https"}
            and bool(parts.hostname)
            and not any(char.isspace() for char in url)
        )
    except ValueError:
        web_address = False
    if d.get("source_url") is not None and not web_address:
        errors.append(f"deadline '{did}' has source_url '{url}', which is not a web address")
    note = d.get("source_note")
    if note is not None and not str(note).strip():
        errors.append(f"deadline '{did}' has an empty source_note. Remove it or say what was read")
    raw = d.get("verified_on")
    if raw is None:
        return
    seen = parse_day(raw)
    if not seen:
        errors.append(f"deadline '{did}' has invalid verified_on '{raw}', must be YYYY-MM-DD format")
    elif seen > today:
        errors.append(f"deadline '{did}' has verified_on {seen} in the future")
    elif (today - seen).days > SOURCE_STALE_DAYS:
        warnings.append(
            f"deadline '{did}' source was last read {(today - seen).days} days ago on {seen}. Re-read {url}"
        )


def validate_pattern_dates(p, pid, today):
    """added and last_changed are real days, in order, and not in the future."""
    days = {}
    for field in ("added", "last_changed"):
        if p.get(field):
            days[field] = parse_day(p[field])
            if days[field] is None:
                errors.append(f"{pid} has invalid {field} '{p[field]}', must be YYYY-MM-DD")
            elif days[field] > today:
                errors.append(f"{pid} has {field} {p[field]}, which is in the future")
    if days.get("added") and days.get("last_changed") and days["last_changed"] < days["added"]:
        errors.append(f"{pid} last_changed is before added")


def validate_deadline_dates(d, did, today):
    """Date order, and an owner for a deadline that has passed (#660)."""
    eff, mand, enf = (
        parse_day(d.get(k)) for k in ("effective_date", "mandatory_date", "enforcement_date")
    )
    if eff and mand and eff > mand:
        errors.append(
            f"deadline '{did}' has effective_date {eff} after mandatory_date {mand}"
        )
    if mand and enf and mand > enf:
        errors.append(
            f"deadline '{did}' has mandatory_date {mand} after enforcement_date {enf}"
        )
    if mand and mand < today and not str(d.get("absorbed_into") or "").strip():
        days = (today - mand).days
        msg = (
            f"deadline '{did}' passed {days} day(s) ago on {mand} with no absorbed_into. "
            "Name the doc section that now carries the rule."
        )
        grace = PASSED_GRACE_DAYS
        if d.get("day_announced") is False:
            grace = UNANNOUNCED_GRACE_DAYS
            msg += " The day was never announced, so read the source again and set the real date."
        if days > grace:
            errors.append(msg)
        else:
            warnings.append(msg)


def main():
    # 1. Validate rejection patterns
    if not os.path.exists(PATTERNS):
        errors.append(f"File not found: {PATTERNS}")
        return finish()

    try:
        data = json.load(open(PATTERNS, encoding="utf-8"))
    except Exception as e:
        errors.append(f"Failed to parse rejection-patterns.json: {e}")
        return finish()

    patterns = data.get("patterns", [])
    if not patterns:
        errors.append("rejection-patterns.json has no patterns")
    else:
        ids = set()
        for p in patterns:
            pid = p.get("id", "<no id>")
            for f in REQUIRED_PATTERN:
                if not p.get(f):
                    errors.append(f"{pid} missing required field {f}")
            if pid in ids:
                errors.append(f"duplicate pattern id {pid}")
            ids.add(pid)
            if p.get("severity") not in SEVERITIES:
                errors.append(f"{pid} has invalid severity {p.get('severity')}")
            if p.get("platform") not in PLATFORMS:
                errors.append(f"{pid} has invalid platform {p.get('platform')}")
            validate_pattern_dates(p, pid, datetime.datetime.now(datetime.timezone.utc).date())

    # 2. Validate recipes
    if os.path.exists(RECIPES):
        try:
            recipes = json.load(open(RECIPES, encoding="utf-8")).get("recipes", {})
            for rid in recipes:
                if rid not in ids:
                    errors.append(
                        f"detection recipe '{rid}' has no matching pattern id, it will never surface"
                    )

            with_recipe = set(recipes.keys())
            for p in patterns:
                sig = p.get("signals")
                if sig and p["id"] not in with_recipe:
                    warnings.append(
                        f"{p['id']} has detection signals but no recipe command yet"
                    )
        except Exception as e:
            errors.append(f"Failed to parse detection-recipes.json: {e}")
    else:
        warnings.append("detection-recipes.json not found")

    # 3. Validate regulatory deadlines
    if not os.path.exists(DEADLINES):
        errors.append(f"File not found: {DEADLINES}")
    else:
        try:
            deadline_data = json.load(open(DEADLINES, encoding="utf-8"))
            deadlines = deadline_data.get("deadlines", [])
            if not deadlines:
                errors.append("regulatory-deadlines.json has no deadlines list")
            else:
                deadline_ids = set()
                for d in deadlines:
                    did = d.get("id", "<no id>")
                    if not did or did == "<no id>":
                        errors.append("deadline entry missing 'id' field")
                    elif did in deadline_ids:
                        errors.append(f"duplicate deadline id '{did}'")
                    deadline_ids.add(did)

                    for f in REQUIRED_DEADLINE:
                        if f not in d or d[f] is None:
                            errors.append(
                                f"deadline '{did}' missing required field '{f}'"
                            )

                    validate_section_paths(d, did)
                    if d.get("priority") not in SEVERITIES:
                        errors.append(
                            f"deadline '{did}' has invalid priority '{d.get('priority')}'"
                        )

                    # Validate date formats
                    for date_field in [
                        "effective_date",
                        "mandatory_date",
                        "enforcement_date",
                    ]:
                        val = d.get(date_field)
                        if val and val != "none":
                            validate_date(val, date_field, did)
                    today = datetime.datetime.now(datetime.timezone.utc).date()
                    validate_deadline_dates(d, did, today)
                    validate_provenance(d, did, today)
        except Exception as e:
            errors.append(f"Failed to parse regulatory-deadlines.json: {e}")

    check_versions()
    check_skill_docs()
    return finish(
        len(patterns),
        len(recipes) if "recipes" in locals() else 0,
        len(deadlines) if "deadlines" in locals() else 0,
    )


def check_versions():
    """VERSION, both data files and CITATION.cff must name the same release."""
    vfile = os.environ.get("VERSION_FILE", os.path.join(ROOT, "VERSION"))
    try:
        with open(vfile, encoding="utf-8") as f:
            want = f.read().strip()
    except OSError:
        errors.append(f"VERSION file not found at {vfile}")
        return
    for name in ("rejection-patterns.json", "regulatory-deadlines.json"):
        try:
            with open(os.path.join(ROOT, "data", name), encoding="utf-8") as f:
                got = json.load(f).get("version")
        except Exception:
            continue
        if got != want:
            errors.append(f"data/{name} says version {got}, VERSION says {want}")
    for name in (
        ".claude-plugin/plugin.json",
        ".codex-plugin/plugin.json",
        "directory/app-store-compliance/.claude-plugin/plugin.json",
    ):
        try:
            with open(os.path.join(ROOT, name), encoding="utf-8") as f:
                got = json.load(f).get("version")
        except OSError:
            continue
        except ValueError:
            errors.append(f"{name} is not valid JSON")
            continue
        if got != want:
            errors.append(f"{name} says version {got}, VERSION says {want}")
    try:
        with open(os.path.join(ROOT, "CITATION.cff"), encoding="utf-8") as f:
            cff = f.read()
    except OSError:
        return
    m = re.search(r"^version:\s*['\"]?([^'\"\s]+)", cff, re.M)
    if not m or m.group(1) != want:
        errors.append(f"CITATION.cff says version {m.group(1) if m else 'nothing'}, VERSION says {want}")


def check_skill_docs():
    """The classic skill and the plugin skill must point at the same docs."""
    pairs = (
        ("agent-os/skill/SKILL.md", "skills/app-store-compliance/SKILL.md"),
        ("agent-os/commands/app-store-audit.md", "skills/app-store-audit/SKILL.md"),
    )
    for a, b in pairs:
        texts = []
        for name in (a, b):
            try:
                with open(os.path.join(ROOT, name), encoding="utf-8") as f:
                    texts.append(f.read())
            except OSError:
                break
        if len(texts) != 2:
            continue
        docs = [set(re.findall(r"docs/[A-Z0-9][A-Z0-9-]*\.md", t)) for t in texts]
        for missing, have, other in ((docs[0] - docs[1], a, b), (docs[1] - docs[0], b, a)):
            if missing:
                errors.append(f"{have} names {', '.join(sorted(missing))} and {other} does not")


def finish(npat=0, nrec=0, ndead=0):
    for w in warnings:
        print(f"  warn. {w}")
    for e in errors:
        print(f"  ERROR. {e}")
    if errors:
        print(
            f"\nvalidate. FAILED with {len(errors)} error(s), {len(warnings)} warning(s)"
        )
        return 1
    print(
        f"validate. OK. {npat} patterns, {nrec} recipes, {ndead} deadlines, {len(warnings)} warning(s), 0 errors"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
