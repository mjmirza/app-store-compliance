#!/usr/bin/env python3
"""Validates patterns/recipes/deadlines data files for CI. Exit 0 on
pass, 1 on error; see README.md and AGENTS.md for the check list."""

import json
import os
import re
import sys
import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATTERNS = os.path.join(ROOT, "data", "rejection-patterns.json")
RECIPES = os.path.join(ROOT, "data", "detection-recipes.json")
DEADLINES = os.environ.get(
    "DEADLINES_FILE", os.path.join(ROOT, "data", "regulatory-deadlines.json")
)
# a passed deadline with no absorbed_into is a warning for this many days, then an error
PASSED_GRACE_DAYS = 7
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
    if url and not url.startswith(("https://", "http://")):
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
        if days > PASSED_GRACE_DAYS:
            errors.append(msg)
        else:
            warnings.append(msg)


def main():
    # 1. Validate rejection patterns
    if not os.path.exists(PATTERNS):
        errors.append(f"File not found: {PATTERNS}")
        return finish()

    try:
        data = json.load(open(PATTERNS))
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

    # 2. Validate recipes
    if os.path.exists(RECIPES):
        try:
            recipes = json.load(open(RECIPES)).get("recipes", {})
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
            deadline_data = json.load(open(DEADLINES))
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

    validate_lead_times()
    validate_id_rules()
    check_versions()
    return finish(
        len(patterns),
        len(recipes) if "recipes" in locals() else 0,
        len(deadlines) if "deadlines" in locals() else 0,
    )


LEAD_TIMES = os.environ.get("LEAD_TIMES_FILE", os.path.join(ROOT, "data", "store-lead-times.json"))


def validate_lead_times():
    """Each waiting period names its source. A verified one also carries the day it was read; an unverified one states no number."""
    try:
        with open(LEAD_TIMES, encoding="utf-8") as f:
            entries = json.load(f)["lead_times"]
    except Exception as e:
        errors.append(f"Failed to parse store-lead-times.json: {e}")
        return
    today = datetime.datetime.now(datetime.timezone.utc).date()
    seen_ids = set()
    for d in entries:
        did = d.get("id", "?")
        if did in seen_ids:
            errors.append(f"lead time '{did}' is listed twice")
        seen_ids.add(did)
        for key in ("id", "platform", "applies_to", "gate", "status", "title", "requirement", "source_url"):
            if not str(d.get(key) or "").strip():
                errors.append(f"lead time '{did}' is missing {key}")
        if d.get("platform") not in ("ios", "android", "macos"):
            errors.append(f"lead time '{did}' has platform '{d.get('platform')}'")
        if not str(d.get("source_url") or "").startswith("https://"):
            errors.append(f"lead time '{did}' has a source_url that is not an https address")
        status = d.get("status")
        if status not in ("verified", "unverified"):
            errors.append(f"lead time '{did}' has status '{status}', must be verified or unverified")
        elif status == "unverified" and any(k in d for k in ("min_days", "min_testers", "verified_on")):
            errors.append(f"lead time '{did}' is unverified but states a number or a read date")
        elif status == "verified":
            if not str(d.get("source_note") or "").strip():
                errors.append(f"lead time '{did}' needs a source_note saying what was read")
            day = parse_day(d.get("verified_on"))
            if not day:
                errors.append(f"lead time '{did}' needs verified_on as YYYY-MM-DD")
            elif day > today:
                errors.append(f"lead time '{did}' has verified_on {day} in the future")
            elif (today - day).days > SOURCE_STALE_DAYS:
                warnings.append(f"lead time '{did}' source was last read {(today - day).days} days ago on {day}. Re-read {d['source_url']}")


ID_RULES = os.environ.get("ID_RULES_FILE", os.path.join(ROOT, "data", "store-id-rules.json"))


def validate_id_rules():
    """Each ID rule names its source. A verified one also carries the day it was read; an unverified one states no format."""
    try:
        with open(ID_RULES, encoding="utf-8") as f:
            entries = json.load(f)["id_rules"]
    except Exception as e:
        errors.append(f"Failed to parse store-id-rules.json: {e}")
        return
    today = datetime.datetime.now(datetime.timezone.utc).date()
    seen_ids = set()
    for d in entries:
        did = d.get("id", "?")
        if did in seen_ids:
            errors.append(f"id rule '{did}' is listed twice")
        seen_ids.add(did)
        for key in ("id", "family", "field", "status", "title", "requirement", "source_url"):
            if not str(d.get(key) or "").strip():
                errors.append(f"id rule '{did}' is missing {key}")
        if d.get("family") not in ("apple", "android"):
            errors.append(f"id rule '{did}' has family '{d.get('family')}'")
        if not str(d.get("source_url") or "").startswith("https://"):
            errors.append(f"id rule '{did}' has a source_url that is not an https address")
        status = d.get("status")
        if status not in ("verified", "unverified"):
            errors.append(f"id rule '{did}' has status '{status}', must be verified or unverified")
        elif status == "unverified" and any(k in d for k in ("pattern", "max_length", "verified_on")):
            errors.append(f"id rule '{did}' is unverified but states a format, a limit or a read date")
        elif status == "verified":
            if not str(d.get("source_note") or "").strip():
                errors.append(f"id rule '{did}' needs a source_note saying what was read")
            day = parse_day(d.get("verified_on"))
            if not day:
                errors.append(f"id rule '{did}' needs verified_on as YYYY-MM-DD")
            elif day > today:
                errors.append(f"id rule '{did}' has verified_on {day} in the future")
            elif (today - day).days > SOURCE_STALE_DAYS:
                warnings.append(f"id rule '{did}' source was last read {(today - day).days} days ago on {day}. Re-read {d['source_url']}")


def check_versions():
    """VERSION, both data files and CITATION.cff must name the same release."""
    vfile = os.environ.get("VERSION_FILE", os.path.join(ROOT, "VERSION"))
    try:
        with open(vfile, encoding="utf-8") as f:
            want = f.read().strip()
    except OSError:
        errors.append(f"VERSION file not found at {vfile}")
        return
    for name in ("rejection-patterns.json", "regulatory-deadlines.json", "store-lead-times.json", "store-id-rules.json"):
        try:
            with open(os.path.join(ROOT, "data", name), encoding="utf-8") as f:
                got = json.load(f).get("version")
        except Exception:
            continue
        if got != want:
            errors.append(f"data/{name} says version {got}, VERSION says {want}")
    try:
        with open(os.path.join(ROOT, "CITATION.cff"), encoding="utf-8") as f:
            cff = f.read()
    except OSError:
        return
    m = re.search(r"^version:\s*['\"]?([^'\"\s]+)", cff, re.M)
    if not m or m.group(1) != want:
        errors.append(f"CITATION.cff says version {m.group(1) if m else 'nothing'}, VERSION says {want}")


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
