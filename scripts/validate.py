#!/usr/bin/env python3
"""Validates patterns/recipes/deadlines data files for CI. Exit 0 on
pass, 1 on error; see README.md and AGENTS.md for the check list.

--user-audit  run as part of someone's own audit (release-audit.py --self-check). Maintenance checks that
              depend on today's date, a passed deadline with no absorbed_into, are warnings there, so the
              calendar alone never stops an app audit. CI runs this file without the flag and still fails."""

import json
import os
import re
import sys
import datetime
import unicodedata
from urllib.parse import urlsplit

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
# Set by --user-audit. A date-dependent maintenance finding is a warning instead of an error.
USER_AUDIT = "--user-audit" in sys.argv[1:]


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


def validate_pattern_source(p, pid, today):
    """A pattern changed on the strength of a page names that page and the day it was read."""
    if not any(k in p for k in ("source_url", "verified_on", "source_note")):
        return
    url = str(p.get("source_url") or "").strip()
    if not url.startswith("https://"):
        errors.append(f"{pid} has a source_url that is not an https address")
    day = parse_day(p.get("verified_on"))
    if not day:
        errors.append(f"{pid} needs verified_on as YYYY-MM-DD beside its source_url")
    elif day > today:
        errors.append(f"{pid} has verified_on {day} in the future")
    elif (today - day).days > SOURCE_STALE_DAYS:
        warnings.append(f"{pid} source was last read {(today - day).days} days ago on {day}. Re-read {url}")
    if "source_note" in p and not str(p["source_note"] or "").strip():
        errors.append(f"{pid} has an empty source_note. Remove it or say what was read")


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
        if days > PASSED_GRACE_DAYS and not USER_AUDIT:
            errors.append(msg)
        else:
            warnings.append(msg + (" (maintenance check, a warning in a user audit)" if USER_AUDIT else ""))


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
            validate_pattern_source(p, pid, datetime.datetime.now(datetime.timezone.utc).date())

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

    validate_lead_times()
    validate_pages_hosting()
    validate_store_contacts()
    validate_play_account_data()
    validate_dependency_declarations()
    validate_guard_purpose_strings()
    validate_listing_vocabulary()
    validate_submission_facts()
    validate_distribution_regions()
    validate_id_rules()
    validate_screenshot_sizes()
    validate_play_screenshot_rules()
    validate_store_locales()
    validate_creative_assets()
    validate_screenshot_composition()
    validate_policy_sentences()
    validate_app_preview_specs()
    validate_lookup_facts()
    validate_update_checks()
    check_versions()
    check_skill_docs()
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


PAGES_HOSTING = os.environ.get("PAGES_HOSTING_FILE", os.path.join(ROOT, "data", "pages-hosting.json"))


def validate_pages_hosting():
    """Each hosting fact names the operator's page. A verified one carries the day it was read; an unverified one states no fact."""
    try:
        with open(PAGES_HOSTING, encoding="utf-8") as f:
            entries = json.load(f)["hosting_facts"]
    except Exception as e:
        errors.append(f"Failed to parse pages-hosting.json: {e}")
        return
    today = datetime.datetime.now(datetime.timezone.utc).date()
    seen_ids = set()
    for d in entries:
        did = d.get("id", "?")
        if did in seen_ids:
            errors.append(f"hosting fact '{did}' is listed twice")
        seen_ids.add(did)
        for key in ("id", "host", "status", "title", "fact", "source_url"):
            if not str(d.get(key) or "").strip():
                errors.append(f"hosting fact '{did}' is missing {key}")
        if not str(d.get("source_url") or "").startswith("https://"):
            errors.append(f"hosting fact '{did}' has a source_url that is not an https address")
        status = d.get("status")
        if status not in ("verified", "unverified"):
            errors.append(f"hosting fact '{did}' has status '{status}', must be verified or unverified")
        elif status == "unverified" and "verified_on" in d:
            errors.append(f"hosting fact '{did}' is unverified but states a read date")
        elif status == "verified":
            if not str(d.get("source_note") or "").strip():
                errors.append(f"hosting fact '{did}' needs a source_note saying what was read")
            day = parse_day(d.get("verified_on"))
            if not day:
                errors.append(f"hosting fact '{did}' needs verified_on as YYYY-MM-DD")
            elif day > today:
                errors.append(f"hosting fact '{did}' has verified_on {day} in the future")
            elif (today - day).days > SOURCE_STALE_DAYS:
                warnings.append(f"hosting fact '{did}' source was last read {(today - day).days} days ago on {day}. Re-read {d['source_url']}")


STORE_CONTACTS = os.environ.get("STORE_CONTACTS_FILE", os.path.join(ROOT, "data", "store-contacts.json"))
EMAIL_LIKE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def validate_store_contacts():
    """Each contact fact names the operator's page; a verified one carries the day it was read, an unverified one states
    no fact. No real address may appear in the file."""
    try:
        with open(STORE_CONTACTS, encoding="utf-8") as f:
            text = f.read()
        entries = json.loads(text)["contact_facts"]
    except Exception as e:
        errors.append(f"Failed to parse store-contacts.json: {e}")
        return
    if EMAIL_LIKE.search(text):
        errors.append("store-contacts.json must not contain an email address")
    today = datetime.datetime.now(datetime.timezone.utc).date()
    seen_ids = set()
    for d in entries:
        did = d.get("id", "?")
        if did in seen_ids:
            errors.append(f"contact fact '{did}' is listed twice")
        seen_ids.add(did)
        for key in ("id", "store", "contact", "audience", "status", "title", "fact", "source_url"):
            if not str(d.get(key) or "").strip():
                errors.append(f"contact fact '{did}' is missing {key}")
        if d.get("audience") not in ("public", "review", "store"):
            errors.append(f"contact fact '{did}' has audience '{d.get('audience')}', must be public, review or store")
        if not str(d.get("source_url") or "").startswith("https://"):
            errors.append(f"contact fact '{did}' has a source_url that is not an https address")
        status = d.get("status")
        if status not in ("verified", "unverified"):
            errors.append(f"contact fact '{did}' has status '{status}', must be verified or unverified")
        elif status == "unverified" and "verified_on" in d:
            errors.append(f"contact fact '{did}' is unverified but states a read date")
        elif status == "verified":
            if not str(d.get("source_note") or "").strip():
                errors.append(f"contact fact '{did}' needs a source_note saying what was read")
            day = parse_day(d.get("verified_on"))
            if not day:
                errors.append(f"contact fact '{did}' needs verified_on as YYYY-MM-DD")
            elif day > today:
                errors.append(f"contact fact '{did}' has verified_on {day} in the future")
            elif (today - day).days > SOURCE_STALE_DAYS:
                warnings.append(f"contact fact '{did}' source was last read {(today - day).days} days ago on {day}. Re-read {d['source_url']}")


PLAY_ACCOUNT_FILE = os.path.join(ROOT, "data", "play-account-restrictions.json")
HEALTH_TERMS_FILE = os.path.join(ROOT, "data", "health-declaration-terms.json")


def check_read_day(label, entry, did):
    """A verified entry carries the day its page was read and a note on what was read; an unverified one states nothing."""
    today = datetime.datetime.now(datetime.timezone.utc).date()
    if not str(entry.get("source_url") or "").startswith("https://"):
        errors.append(f"{label} '{did}' has a source_url that is not an https address")
    if entry.get("status", "verified") == "unverified":
        if "verified_on" in entry:
            errors.append(f"{label} '{did}' is unverified but states a read date")
        return
    if not str(entry.get("source_note") or "").strip():
        errors.append(f"{label} '{did}' needs a source_note saying what was read")
    day = parse_day(entry.get("verified_on"))
    if not day:
        errors.append(f"{label} '{did}' needs verified_on as YYYY-MM-DD")
    elif day > today:
        errors.append(f"{label} '{did}' has verified_on {day} in the future")
    elif (today - day).days > SOURCE_STALE_DAYS:
        warnings.append(f"{label} '{did}' source was last read {(today - day).days} days ago on {day}. Re-read {entry['source_url']}")


def validate_play_account_data():
    """Organization-only declarations and the health category words: each is tied to Google's page and the day it was read."""
    try:
        with open(PLAY_ACCOUNT_FILE, encoding="utf-8") as f:
            entries = json.load(f)["restrictions"]
        with open(HEALTH_TERMS_FILE, encoding="utf-8") as f:
            terms = json.load(f)
    except Exception as e:
        errors.append(f"Failed to parse play-account-restrictions.json or health-declaration-terms.json: {e}")
        return
    seen = set()
    for d in entries:
        did = d.get("code", "?")
        if did in seen:
            errors.append(f"restriction '{did}' is listed twice")
        seen.add(did)
        for key in ("code", "declaration_screen", "level", "status", "title", "fact", "source_url"):
            if not str(d.get(key) or "").strip():
                errors.append(f"restriction '{did}' is missing {key}")
        if d.get("level") not in ("required", "check"):
            errors.append(f"restriction '{did}' has level '{d.get('level')}', must be required or check")
        if d.get("status") not in ("verified", "unverified"):
            errors.append(f"restriction '{did}' has status '{d.get('status')}', must be verified or unverified")
        check_read_day("restriction", d, did)
    check_read_day("health terms", terms, "file")
    seen = set()
    for c in terms.get("categories", []):
        cid = c.get("id", "?")
        if cid in seen:
            errors.append(f"health category '{cid}' is listed twice")
        seen.add(cid)
        if not c.get("terms") or not str(c.get("definition") or "").strip() or not isinstance(c.get("org_only"), bool):
            errors.append(f"health category '{cid}' needs terms, a definition and a boolean org_only")
DEPENDENCY_RULES = os.environ.get("DEPENDENCY_DECLARATIONS_FILE", os.path.join(ROOT, "data", "dependency-declarations.json"))
DEPENDENCY_ANSWER_KEYS = ("ads", "data", "data_types", "tracking", "regulated", "ai", "ugc", "account_creation", "purchases")


def validate_dependency_declarations():
    """Each dependency rule has a pattern that compiles, answers that exist, and the operator pages and days it was
    read from."""
    try:
        with open(DEPENDENCY_RULES, encoding="utf-8") as f:
            data = json.load(f)
        entries = data["rules"]
    except Exception as e:
        errors.append(f"Failed to parse dependency-declarations.json: {e}")
        return
    today = datetime.datetime.now(datetime.timezone.utc).date()
    seen_ids = set()
    for d in entries:
        did = d.get("id", "?")
        if did in seen_ids:
            errors.append(f"dependency rule '{did}' is listed twice")
        seen_ids.add(did)
        for key in ("id", "label", "store", "pattern", "files", "needs", "play_screens", "sources"):
            if not d.get(key):
                errors.append(f"dependency rule '{did}' is missing {key}")
        try:
            re.compile(d.get("pattern") or "")
        except re.error as e:
            errors.append(f"dependency rule '{did}' has a pattern that does not compile: {e}")
        if d.get("store") not in ("any", "android", "ios"):
            errors.append(f"dependency rule '{did}' has store '{d.get('store')}', must be any, android or ios")
        for key in (d.get("answers") or {}):
            if key not in DEPENDENCY_ANSWER_KEYS:
                errors.append(f"dependency rule '{did}' points to an unknown answer '{key}'")
        for src in d.get("sources") or []:
            if not str(src.get("url") or "").startswith("https://"):
                errors.append(f"dependency rule '{did}' has a source that is not an https address")
            if not str(src.get("note") or "").strip():
                errors.append(f"dependency rule '{did}' needs a note on each source saying what was read")
            day = parse_day(src.get("verified_on"))
            if not day:
                errors.append(f"dependency rule '{did}' needs verified_on as YYYY-MM-DD on each source")
            elif day > today:
                errors.append(f"dependency rule '{did}' has verified_on {day} in the future")
            elif (today - day).days > SOURCE_STALE_DAYS:
                warnings.append(f"dependency rule '{did}' source was last read {(today - day).days} days ago on {day}. Re-read {src['url']}")
    if not isinstance(data.get("foreground_service_types"), dict) or not data["foreground_service_types"]:
        errors.append("dependency-declarations.json needs foreground_service_types")


GUARD_PURPOSE_FILE = os.environ.get("GUARD_PURPOSE_STRINGS_FILE", os.path.join(ROOT, "data", "guard-purpose-strings.json"))
GUARD_PURPOSE_CAPABILITIES = ("camera", "location", "photos", "contacts", "microphone")
GUARD_PURPOSE_KEY = re.compile(r"^NS[A-Za-z]+UsageDescription$")
GUARD_EXPO_OPTION = re.compile(r"^[a-z][A-Za-z]*Permission$")


def validate_guard_purpose_strings():
    """The package table the guard reads (issue A4). A verified entry names the package page it was read from and the
    day, and every purpose string it asks for. A conditional one names what in the app's code makes it apply. An
    unverified entry states nothing."""
    try:
        with open(GUARD_PURPOSE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        entries = data["packages"]
        checked = data["checked_capabilities"]
    except Exception as e:
        errors.append(f"Failed to parse guard-purpose-strings.json: {e}")
        return
    if not isinstance(checked, list) or not checked or any(c not in GUARD_PURPOSE_CAPABILITIES for c in checked):
        errors.append(f"guard-purpose-strings.json checked_capabilities must be a non-empty list from {', '.join(GUARD_PURPOSE_CAPABILITIES)}")
    today = datetime.datetime.now(datetime.timezone.utc).date()
    seen = set()
    for d in entries:
        did = d.get("id") or d.get("package") or "?"
        key = (d.get("ecosystem"), d.get("package"))
        if key in seen:
            errors.append(f"guard package '{did}' is listed twice")
        seen.add(key)
        if d.get("ecosystem") not in ("npm", "pub"):
            errors.append(f"guard package '{did}' has ecosystem '{d.get('ecosystem')}', must be npm or pub")
        if not str(d.get("package") or "").strip():
            errors.append(f"guard package '{did}' is missing package")
        status = d.get("status")
        if status == "unverified":
            if d.get("requires") or d.get("verified_on"):
                errors.append(f"guard package '{did}' is unverified and must state no requires and no verified_on")
            continue
        if status != "verified":
            errors.append(f"guard package '{did}' has status '{status}', must be verified or unverified")
            continue
        if not str(d.get("source_url") or "").startswith("https://"):
            errors.append(f"guard package '{did}' needs an https source_url")
        if not str(d.get("source_note") or "").strip():
            errors.append(f"guard package '{did}' needs a source_note saying what was read")
        day = parse_day(d.get("verified_on"))
        if not day:
            errors.append(f"guard package '{did}' needs verified_on as YYYY-MM-DD")
        elif day > today:
            errors.append(f"guard package '{did}' has verified_on {day} in the future")
        elif (today - day).days > SOURCE_STALE_DAYS:
            warnings.append(f"guard package '{did}' was last read {(today - day).days} days ago on {day}. Re-read {d.get('source_url')}")
        needs = d.get("requires")
        if not isinstance(needs, list) or not needs:
            errors.append(f"guard package '{did}' is verified and needs requires")
            continue
        for n in needs:
            cap = n.get("capability")
            if cap not in GUARD_PURPOSE_CAPABILITIES:
                errors.append(f"guard package '{did}' has capability '{cap}', must be one of {', '.join(GUARD_PURPOSE_CAPABILITIES)}")
            keys = n.get("keys")
            if not isinstance(keys, list) or not keys or any(not GUARD_PURPOSE_KEY.match(str(k)) for k in keys):
                errors.append(f"guard package '{did}' needs keys as NS...UsageDescription names for {cap}")
            says = n.get("page_says")
            if says not in ("required", "conditional"):
                errors.append(f"guard package '{did}' has page_says '{says}' for {cap}, must be required or conditional")
            if says == "conditional" and not str(n.get("condition") or "").strip():
                errors.append(f"guard package '{did}' needs the page's condition for its conditional {cap} entry")
            if n.get("trigger") is not None:
                try:
                    re.compile(n["trigger"])
                except (re.error, TypeError) as e:
                    errors.append(f"guard package '{did}' has a {cap} trigger that does not compile: {e}")
            opts = n.get("expo_options")
            if opts is not None:
                if d.get("ecosystem") != "npm":
                    errors.append(f"guard package '{did}' has expo_options but is not an npm package")
                elif not isinstance(opts, list) or any(not GUARD_EXPO_OPTION.match(str(o)) for o in opts):
                    errors.append(f"guard package '{did}' has expo_options that are not plugin option names ending in Permission")


LISTING_VOCABULARY = os.environ.get("LISTING_VOCABULARY_FILE", os.path.join(ROOT, "data", "listing-vocabulary.json"))
VOCABULARY_GROUPS = ("ranking", "future", "other_platforms", "subscription", "terms_words", "curse", "popular_apps")


def validate_listing_vocabulary():
    """The words metadata-audit.py looks for: every group it needs, each tied to sources that name the page and the
    day it was read, and each word written in the form the audit matches (NFKC, lower case)."""
    try:
        with open(LISTING_VOCABULARY, encoding="utf-8") as f:
            data = json.load(f)
        sources, groups = data["sources"], data["groups"]
    except Exception as e:
        errors.append(f"Failed to parse listing-vocabulary.json: {e}")
        return
    for sid, src in sources.items():
        check_read_day("listing vocabulary source", src, sid)
    for name in VOCABULARY_GROUPS:
        group = groups.get(name)
        if not isinstance(group, dict):
            errors.append(f"listing vocabulary has no group '{name}', which metadata-audit.py needs")
            continue
        refs = group.get("sources") or []
        if not refs:
            errors.append(f"listing vocabulary group '{name}' names no source")
        for ref in refs:
            if ref not in sources:
                errors.append(f"listing vocabulary group '{name}' names an unknown source '{ref}'")
        terms = group.get("terms")
        if not isinstance(terms, list) or not terms:
            errors.append(f"listing vocabulary group '{name}' has no terms")
            continue
        seen = set()
        for term in terms:
            if not isinstance(term, str) or not term.strip():
                errors.append(f"listing vocabulary group '{name}' has an empty term")
                continue
            if term != unicodedata.normalize("NFKC", term).lower() or term != term.strip():
                errors.append(f"listing vocabulary group '{name}' term '{term}' is not in NFKC lower case, so it never matches")
            if term in seen:
                errors.append(f"listing vocabulary group '{name}' lists '{term}' twice")
            seen.add(term)
    for name in groups:
        if name not in VOCABULARY_GROUPS:
            errors.append(f"listing vocabulary group '{name}' is not read by metadata-audit.py")


REGION_RULES = os.environ.get("DISTRIBUTION_REGIONS_FILE", os.path.join(ROOT, "data", "store-distribution-regions.json"))
REGION_CONDITIONS = ("any", "game", "paid_or_purchases", "mature_game", "location", "minors")


def validate_distribution_regions():
    """Each country rule names its source and condition. Only a verified rule may remove a country."""
    try:
        with open(REGION_RULES, encoding="utf-8") as f:
            entries = json.load(f)["region_rules"]
    except Exception as e:
        errors.append(f"Failed to parse store-distribution-regions.json: {e}")
        return
    today = datetime.datetime.now(datetime.timezone.utc).date()
    seen_ids = set()
    for d in entries:
        did = d.get("id", "?")
        if did in seen_ids:
            errors.append(f"region rule '{did}' is listed twice")
        seen_ids.add(did)
        for key in ("id", "country", "name", "store", "applies_when", "action", "status", "reason", "source_url", "source_note"):
            if not str(d.get(key) or "").strip():
                errors.append(f"region rule '{did}' is missing {key}")
        if not re.fullmatch(r"[A-Z]{2}", str(d.get("country") or "")):
            errors.append(f"region rule '{did}' needs a two-letter country code")
        for key, allowed in (("store", ("apple", "android", "any")), ("applies_when", REGION_CONDITIONS),
                             ("action", ("exclude", "check")), ("status", ("verified", "unverified"))):
            if d.get(key) not in allowed:
                errors.append(f"region rule '{did}' has {key} '{d.get(key)}', must be one of {', '.join(allowed)}")
        if not str(d.get("source_url") or "").startswith("https://"):
            errors.append(f"region rule '{did}' has a source_url that is not an https address")
        if d.get("status") == "unverified":
            if d.get("action") == "exclude":
                errors.append(f"region rule '{did}' is unverified and must not exclude a country")
            if "verified_on" in d:
                errors.append(f"region rule '{did}' is unverified but states a read date")
        elif d.get("status") == "verified":
            day = parse_day(d.get("verified_on"))
            if not day or day > today:
                errors.append(f"region rule '{did}' needs verified_on as YYYY-MM-DD, not in the future")
            elif (today - day).days > SOURCE_STALE_DAYS:
                warnings.append(f"region rule '{did}' source was last read {(today - day).days} days ago on {day}. Re-read {d['source_url']}")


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
        for key in ("id", "family", "field", "status", "title", "requirement", "title_ja", "requirement_ja", "source_url"):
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


SCREENSHOT_SIZES = os.environ.get("SCREENSHOT_SIZES_FILE", os.path.join(ROOT, "data", "store-screenshot-sizes.json"))


SCREENSHOT_FLAGS = ("required", "same_size_across_locales")


def validate_screenshot_sizes():
    """Each screenshot size entry names the operator's page. A verified one carries the day it was read and whole pixel
    sizes; an unverified one states no size and no requirement. No entry may name an API display type: that mapping was
    not read anywhere. required and same_size_across_locales are true when present, and one kind of device has at most
    one required device size, because the first is the one judged."""
    try:
        with open(SCREENSHOT_SIZES, encoding="utf-8") as f:
            entries = json.load(f)["screenshot_sizes"]
    except Exception as e:
        errors.append(f"Failed to parse store-screenshot-sizes.json: {e}")
        return
    today = datetime.datetime.now(datetime.timezone.utc).date()
    seen_ids, required_kinds = set(), set()
    for d in entries:
        did = d.get("id", "?")
        if did in seen_ids:
            errors.append(f"screenshot size '{did}' is listed twice")
        seen_ids.add(did)
        for flag in SCREENSHOT_FLAGS:
            if flag in d and d[flag] is not True:
                errors.append(f"screenshot size '{did}' has {flag} '{d[flag]}', must be true or left out")
        if any(flag in d for flag in SCREENSHOT_FLAGS) and d.get("status") != "verified":
            errors.append(f"screenshot size '{did}' is not verified but states a requirement")
        if d.get("required") is True:
            if d.get("kind") in required_kinds:
                errors.append(f"screenshot size '{did}' is a second required size for kind '{d.get('kind')}'")
            required_kinds.add(d.get("kind"))
        for key in ("id", "family", "kind", "status", "title", "source_url"):
            if not str(d.get(key) or "").strip():
                errors.append(f"screenshot size '{did}' is missing {key}")
        if not str(d.get("source_url") or "").startswith("https://"):
            errors.append(f"screenshot size '{did}' has a source_url that is not an https address")
        if any("display" in key.lower() for key in d):
            errors.append(f"screenshot size '{did}' names a display type, which no source read so far states")
        status = d.get("status")
        if status not in ("verified", "unverified"):
            errors.append(f"screenshot size '{did}' has status '{status}', must be verified or unverified")
        elif status == "unverified" and any(k in d for k in ("sizes", "verified_on")):
            errors.append(f"screenshot size '{did}' is unverified but states a size or a read date")
        elif status == "verified":
            sizes = d.get("sizes")
            if (not isinstance(sizes, list) or not sizes
                    or any(not isinstance(s, list) or len(s) != 2 or any(type(n) is not int or n <= 0 for n in s) for s in sizes)):
                errors.append(f"screenshot size '{did}' needs sizes as a list of [width, height] in whole pixels")
            elif len({tuple(s) for s in sizes}) != len(sizes):
                errors.append(f"screenshot size '{did}' lists a size twice")
            if not str(d.get("source_note") or "").strip():
                errors.append(f"screenshot size '{did}' needs a source_note saying what was read")
            day = parse_day(d.get("verified_on"))
            if not day:
                errors.append(f"screenshot size '{did}' needs verified_on as YYYY-MM-DD")
            elif day > today:
                errors.append(f"screenshot size '{did}' has verified_on {day} in the future")
            elif (today - day).days > SOURCE_STALE_DAYS:
                warnings.append(f"screenshot size '{did}' source was last read {(today - day).days} days ago on {day}. Re-read {d['source_url']}")


PLAY_SCREENSHOT_RULES = os.environ.get("PLAY_SCREENSHOT_RULES_FILE", os.path.join(ROOT, "data", "store-play-screenshot-rules.json"))
PLAY_RULE_KINDS = ("phone", "tablet", "format")


def validate_play_screenshot_rules():
    """Each Google Play screenshot rule names the operator's page. A verified one carries the day it was read and whole
    numbers (a range for a phone or tablet, a byte limit and the alpha answer for the file form); an unverified one states
    no number. A kind is listed at most once, because the first entry for a kind is the one used."""
    try:
        with open(PLAY_SCREENSHOT_RULES, encoding="utf-8") as f:
            entries = json.load(f)["screenshot_rules"]
    except Exception as e:
        errors.append(f"Failed to parse store-play-screenshot-rules.json: {e}")
        return
    today = datetime.datetime.now(datetime.timezone.utc).date()
    seen_ids, seen_kinds = set(), set()
    numbers = ("min_side", "max_side", "max_ratio", "max_bytes", "alpha_allowed")
    for d in entries:
        did = d.get("id", "?")
        if did in seen_ids:
            errors.append(f"play screenshot rule '{did}' is listed twice")
        seen_ids.add(did)
        for key in ("id", "family", "kind", "status", "title", "source_url"):
            if not str(d.get(key) or "").strip():
                errors.append(f"play screenshot rule '{did}' is missing {key}")
        if not str(d.get("source_url") or "").startswith("https://"):
            errors.append(f"play screenshot rule '{did}' has a source_url that is not an https address")
        kind = d.get("kind")
        if kind not in PLAY_RULE_KINDS:
            errors.append(f"play screenshot rule '{did}' has kind '{kind}', must be one of {', '.join(PLAY_RULE_KINDS)}")
        elif kind in seen_kinds:
            errors.append(f"play screenshot rule '{did}' lists the kind '{kind}' a second time")
        seen_kinds.add(kind)
        status = d.get("status")
        if status not in ("verified", "unverified"):
            errors.append(f"play screenshot rule '{did}' has status '{status}', must be verified or unverified")
        elif status == "unverified" and any(k in d for k in numbers + ("verified_on",)):
            errors.append(f"play screenshot rule '{did}' is unverified but states a number or a read date")
        elif status == "verified":
            if kind in ("phone", "tablet"):
                low, high, ratio = d.get("min_side"), d.get("max_side"), d.get("max_ratio")
                if any(type(n) is not int or n <= 0 for n in (low, high)) or low > high:
                    errors.append(f"play screenshot rule '{did}' needs min_side and max_side as whole pixels, the minimum not above the maximum")
                if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or not 1 <= ratio <= 100:
                    errors.append(f"play screenshot rule '{did}' needs max_ratio as a number from 1 to 100")
            elif kind == "format":
                if type(d.get("max_bytes")) is not int or d["max_bytes"] <= 0 or not isinstance(d.get("alpha_allowed"), bool):
                    errors.append(f"play screenshot rule '{did}' needs max_bytes as whole bytes and alpha_allowed as true or false")
            if not str(d.get("source_note") or "").strip():
                errors.append(f"play screenshot rule '{did}' needs a source_note saying what was read")
            day = parse_day(d.get("verified_on"))
            if not day:
                errors.append(f"play screenshot rule '{did}' needs verified_on as YYYY-MM-DD")
            elif day > today:
                errors.append(f"play screenshot rule '{did}' has verified_on {day} in the future")
            elif (today - day).days > SOURCE_STALE_DAYS:
                warnings.append(f"play screenshot rule '{did}' source was last read {(today - day).days} days ago on {day}. Re-read {d['source_url']}")


STORE_LOCALES = os.environ.get("STORE_LOCALES_FILE", os.path.join(ROOT, "data", "store-locales.json"))
LOCALE_CODE = re.compile(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,4})?\Z")


def validate_store_locales():
    """Each store's language list names the operator's page and the day it was read, and every pair joins a code that
    one store lists to a code the other lists, each code at most once."""
    try:
        with open(STORE_LOCALES, encoding="utf-8") as f:
            data = json.load(f)
        stores, pairs = data["stores"], data["pairs"]
    except Exception as e:
        errors.append(f"Failed to parse store-locales.json: {e}")
        return
    today = datetime.datetime.now(datetime.timezone.utc).date()
    codes = {}
    for store in ("apple", "google"):
        d = stores.get(store) if isinstance(stores, dict) else None
        if not isinstance(d, dict):
            errors.append(f"store locales are missing the store '{store}'")
            continue
        if not str(d.get("source_url") or "").startswith("https://"):
            errors.append(f"store locales '{store}' has a source_url that is not an https address")
        if not str(d.get("source_note") or "").strip():
            errors.append(f"store locales '{store}' needs a source_note saying what was read")
        day = parse_day(d.get("verified_on"))
        if not day:
            errors.append(f"store locales '{store}' needs verified_on as YYYY-MM-DD")
        elif day > today:
            errors.append(f"store locales '{store}' has verified_on {day} in the future")
        elif (today - day).days > SOURCE_STALE_DAYS:
            warnings.append(f"store locales '{store}' source was last read {(today - day).days} days ago on {day}. Re-read {d['source_url']}")
        items = d.get("locales")
        if not isinstance(items, list) or not items:
            errors.append(f"store locales '{store}' needs a list of locales")
            continue
        seen = set()
        for item in items:
            code = item.get("code") if isinstance(item, dict) else None
            if not isinstance(code, str) or not LOCALE_CODE.match(code) or not str(item.get("name") or "").strip():
                errors.append(f"store locales '{store}' has an entry without a name and a language code: {item!r}")
            elif code.lower() in seen:
                errors.append(f"store locales '{store}' lists the code {code} twice")
            else:
                seen.add(code.lower())
        codes[store] = {item.get("code") for item in items if isinstance(item, dict)}
    if not isinstance(pairs, list):
        errors.append("store locales need a list of pairs")
        return
    used = {"apple": set(), "google": set()}
    for pair in pairs:
        if not isinstance(pair, dict) or pair.get("basis") not in ("same_name", "name_alias"):
            errors.append(f"store locale pair {pair!r} needs a basis of same_name or name_alias")
            continue
        for store in ("apple", "google"):
            code = pair.get(store)
            if store in codes and code not in codes[store]:
                errors.append(f"store locale pair {pair!r} names {code}, which the {store} list does not have")
            elif code in used[store]:
                errors.append(f"store locale pair {pair!r} uses the {store} code {code} a second time")
            used[store].add(code)
SCREENSHOT_COMPOSITION = os.environ.get("SCREENSHOT_COMPOSITION_FILE",
                                        os.path.join(ROOT, "data", "store-screenshot-composition.json"))
COMPOSITION_KINDS = ("in_use", "no_prices", "other_platforms", "creative_assets", "generic_device", "tagline_share", "placeholder",
                     "fictional_data",
                     "avoid_terms", "device_imagery", "metadata_policy", "feature_graphic", "feature_design")
COMPOSITION_FIGURES = ("max_share", "terms", "cta_terms", "terms_ja", "size", "formats", "alpha_allowed")


def validate_screenshot_composition():
    """Each fact about a composed screenshot or the feature graphic names the operator's page. A verified one carries the
    day it was read and a statement, and its machine fields are well formed (a share from 0 to 1, a list of words, a pixel
    size); an unverified one states no figure and no word. A Japanese word list must say it is Launch Tower's own."""
    try:
        with open(SCREENSHOT_COMPOSITION, encoding="utf-8") as f:
            entries = json.load(f)["composition_rules"]
        if not isinstance(entries, list) or not all(isinstance(d, dict) for d in entries):
            raise ValueError("composition_rules must be a list of objects")
    except Exception as e:
        errors.append(f"Failed to parse store-screenshot-composition.json: {e}")
        return
    seen = set()
    for d in entries:
        did = d.get("id", "?")
        if did in seen:
            errors.append(f"composition rule '{did}' is listed twice")
        seen.add(did)
        for key in ("id", "family", "kind", "status", "title", "source_url"):
            if not str(d.get(key) or "").strip():
                errors.append(f"composition rule '{did}' is missing {key}")
        if d.get("family") not in ("apple", "google-play"):
            errors.append(f"composition rule '{did}' has family '{d.get('family')}', must be apple or google-play")
        if d.get("kind") not in COMPOSITION_KINDS:
            errors.append(f"composition rule '{did}' has kind '{d.get('kind')}', must be one of {', '.join(COMPOSITION_KINDS)}")
        status = d.get("status")
        if status not in ("verified", "unverified"):
            errors.append(f"composition rule '{did}' has status '{status}', must be verified or unverified")
            continue
        if status == "unverified":
            if any(key in d for key in COMPOSITION_FIGURES + ("statement",)):
                errors.append(f"composition rule '{did}' is unverified but states a figure, a word or a statement")
            check_read_day("composition rule", d, did)
            continue
        check_read_day("composition rule", d, did)
        if not str(d.get("statement") or "").strip():
            errors.append(f"composition rule '{did}' needs a statement saying what the page says")
        share = d.get("max_share")
        if "max_share" in d and (isinstance(share, bool) or not isinstance(share, (int, float)) or not 0 < share <= 1):
            errors.append(f"composition rule '{did}' needs max_share as a number above 0 and at most 1")
        if d.get("kind") == "tagline_share" and "max_share" not in d:
            errors.append(f"composition rule '{did}' is a tagline share without max_share")
        for key in ("terms", "cta_terms", "terms_ja"):
            if key in d and (not isinstance(d[key], list) or not all(isinstance(t, str) and t.strip() for t in d[key])):
                errors.append(f"composition rule '{did}' needs {key} as a list of words")
        if d.get("kind") == "avoid_terms" and (not d.get("terms") or d.get("applies_to") not in ("screenshot", "feature_graphic")):
            errors.append(f"composition rule '{did}' needs terms and applies_to (screenshot or feature_graphic)")
        if "terms_ja" in d and "Launch Tower" not in str(d.get("terms_ja_note") or ""):
            errors.append(f"composition rule '{did}' has terms_ja without a terms_ja_note saying they are Launch Tower's own")
        if d.get("kind") == "feature_graphic":
            size = d.get("size")
            if (not isinstance(size, list) or len(size) != 2 or not all(type(n) is int and n > 0 for n in size)
                    or not isinstance(d.get("alpha_allowed"), bool)):
                errors.append(f"composition rule '{did}' needs size as two whole pixels and alpha_allowed as true or false")
        if "applies_to_screenshots" in d and d["applies_to_screenshots"] not in ("yes", "no", "not_stated"):
            errors.append(f"composition rule '{did}' has applies_to_screenshots that is not yes, no or not_stated")


CREATIVE_ASSETS = os.environ.get("CREATIVE_ASSETS_FILE", os.path.join(ROOT, "data", "store-creative-assets.json"))


def validate_creative_assets():
    """Each header, search or universal art entry names the operator's page. A verified one carries the day it was read,
    an extension list, an alpha rule and either an exact size or a min and max size; an unverified one states none.
    No entry may state what a device crops: Apple does not publish it."""
    try:
        with open(CREATIVE_ASSETS, encoding="utf-8") as f:
            entries = json.load(f)["creative_assets"]
        if not isinstance(entries, list) or not all(isinstance(d, dict) for d in entries):
            raise ValueError("creative_assets must be a list of objects")
    except Exception as e:
        errors.append(f"Failed to parse store-creative-assets.json: {e}")
        return
    today = datetime.datetime.now(datetime.timezone.utc).date()
    seen_ids, seen_places = set(), set()

    def pair(value):
        return isinstance(value, list) and len(value) == 2 and all(type(n) is int and n > 0 for n in value)

    for d in entries:
        did = d.get("id", "?")
        if did in seen_ids:
            errors.append(f"creative asset '{did}' is listed twice")
        seen_ids.add(did)
        for key in ("id", "family", "placement", "status", "title", "source_url"):
            if not str(d.get(key) or "").strip():
                errors.append(f"creative asset '{did}' is missing {key}")
        if d.get("placement") not in ("header", "search", "universal"):
            errors.append(f"creative asset '{did}' has placement '{d.get('placement')}', must be header, search or universal")
        elif d["placement"] in seen_places:
            errors.append(f"creative asset placement '{d['placement']}' is listed twice")
        seen_places.add(d.get("placement"))
        if not str(d.get("source_url") or "").startswith("https://"):
            errors.append(f"creative asset '{did}' has a source_url that is not an https address")
        if any("crop" in key.lower() or "iphone" in key.lower() for key in d):
            errors.append(f"creative asset '{did}' states a device crop, which Apple does not publish")
        status = d.get("status")
        if status not in ("verified", "unverified"):
            errors.append(f"creative asset '{did}' has status '{status}', must be verified or unverified")
        elif status == "unverified" and any(k in d for k in ("exact_size", "min_size", "max_size", "extensions", "verified_on")):
            errors.append(f"creative asset '{did}' is unverified but states a size, an extension or a read date")
        elif status == "verified":
            exact = "exact_size" in d
            if exact == ("min_size" in d or "max_size" in d):
                errors.append(f"creative asset '{did}' needs either exact_size or both min_size and max_size")
            elif exact and not pair(d["exact_size"]):
                errors.append(f"creative asset '{did}' needs exact_size as [width, height] in whole pixels")
            elif not exact and not (pair(d.get("min_size")) and pair(d.get("max_size"))
                                    and all(a <= b for a, b in zip(d["min_size"], d["max_size"]))):
                errors.append(f"creative asset '{did}' needs min_size and max_size as [width, height] in whole pixels, min not above max")
            if not pair(d.get("aspect")):
                errors.append(f"creative asset '{did}' needs aspect as [width, height] in whole numbers")
            ext = d.get("extensions")
            if not isinstance(ext, list) or not ext or any(not isinstance(e, str) or not e.startswith(".") or e != e.lower() for e in ext):
                errors.append(f"creative asset '{did}' needs extensions as lower-case strings that start with a dot")
            if d.get("alpha") is not False:
                errors.append(f"creative asset '{did}' needs alpha set to false: the page says no alpha channel is accepted")
            area = d.get("safe_area")
            if area is not None and not (isinstance(area, dict) and pair(area.get("canvas"))
                                         and all(type(area.get(k)) is int and area[k] >= 0 for k in ("x", "y"))
                                         and all(type(area.get(k)) is int and area[k] > 0 for k in ("width", "height"))):
                errors.append(f"creative asset '{did}' has a safe_area that is not whole pixels with a canvas")
            if not str(d.get("source_note") or "").strip():
                errors.append(f"creative asset '{did}' needs a source_note saying what was read")
            day = parse_day(d.get("verified_on"))
            if not day:
                errors.append(f"creative asset '{did}' needs verified_on as YYYY-MM-DD")
            elif day > today:
                errors.append(f"creative asset '{did}' has verified_on {day} in the future")
            elif (today - day).days > SOURCE_STALE_DAYS:
                warnings.append(f"creative asset '{did}' source was last read {(today - day).days} days ago on {day}. Re-read {d['source_url']}")


POLICY_SENTENCES = os.environ.get("POLICY_SENTENCES_FILE", os.path.join(ROOT, "data", "policy-sentences.json"))
POLICY_CAUSE = re.compile(r"always|nothing_collected|requests|requests_days|has:(developer|email|services|purposes)"
                          r"|answer:\w+=\w+|each:(data_types|purposes|services)")
POLICY_PLACEHOLDERS = {"app", "developer", "date", "email", "label", "service", "deletion_days"}
POLICY_LAW = re.compile(r"GDPR|CCPA|COPPA|個人情報保護法|法律|\blaw\b", re.IGNORECASE)


def policy_forbidden(text, lang, words):
    """The forbidden words in a fixed text: Japanese as written, English as whole words."""
    hits = []
    for word in words:
        pattern = re.escape(word) if lang == "ja" else r"(?<![A-Za-z])" + re.escape(word) + r"(?![A-Za-z])"
        if re.search(pattern, text, re.IGNORECASE):
            hits.append(word)
    return hits


def validate_policy_sentences():
    """The fixed sentences of the policy and support page drafts. Every sentence has both languages, one known cause (the
    answer that selects it) and placeholders that match across languages; none holds an absolute word or cites a law,
    because the draft may not say more than the answer does. A requirement names the operator's page and the day it was read."""
    try:
        with open(POLICY_SENTENCES, encoding="utf-8") as f:
            data = json.load(f)
        sentences, sections, requirements = data["sentences"], data["sections"], data["requirements"]
        forbidden, ui = data["forbidden"], data["ui"]
        labels = [data["data_type_labels"], data["purpose_labels"]]
        if not all(isinstance(rows, list) and all(isinstance(d, dict) for d in rows) for rows in (sentences, sections, requirements)):
            raise ValueError("sentences, sections and requirements must be lists of objects")
        if not all(isinstance(forbidden.get(lang), list) and forbidden[lang] and all(isinstance(w, str) and w for w in forbidden[lang])
                   for lang in ("ja", "en")):
            raise ValueError("forbidden needs a non-empty list of words for ja and en")
    except Exception as e:
        errors.append(f"Failed to parse policy-sentences.json: {e}")
        return
    today = datetime.datetime.now(datetime.timezone.utc).date()

    def both(label, texts):
        if not isinstance(texts, dict) or any(not isinstance(texts.get(lang), str) or not texts[lang].strip() for lang in ("ja", "en")):
            errors.append(f"policy {label} needs non-empty text in ja and en")
            return False
        for lang in ("ja", "en"):
            hits = policy_forbidden(texts[lang], lang, forbidden[lang])
            if hits:
                errors.append(f"policy {label} ({lang}) holds the word {', '.join(hits)}, which states more than an answer can")
            if POLICY_LAW.search(texts[lang]):
                errors.append(f"policy {label} ({lang}) cites a law; the draft does not")
        return True

    for name, texts in ui.items():
        both(f"ui text '{name}'", texts)
    for table in labels:
        for code, texts in table.items():
            both(f"label '{code}'", texts)
    section_ids = set()
    for d in sections:
        if d.get("id") in section_ids:
            errors.append(f"policy section '{d.get('id')}' is listed twice")
        section_ids.add(d.get("id"))
        if d.get("page") not in ("privacy", "support"):
            errors.append(f"policy section '{d.get('id')}' has page '{d.get('page')}', must be privacy or support")
        both(f"section '{d.get('id')}' heading", d.get("heading"))
    seen = set()
    for d in sentences:
        sid = d.get("id", "?")
        if sid in seen:
            errors.append(f"policy sentence '{sid}' is listed twice")
        seen.add(sid)
        if not POLICY_CAUSE.fullmatch(str(d.get("cause") or "")):
            errors.append(f"policy sentence '{sid}' has a cause that no answer selects: '{d.get('cause')}'")
        if d.get("section") not in section_ids:
            errors.append(f"policy sentence '{sid}' names section '{d.get('section')}' that does not exist")
        if d.get("kind") not in ("p", "li"):
            errors.append(f"policy sentence '{sid}' has kind '{d.get('kind')}', must be p or li")
        if not both(f"sentence '{sid}'", d):
            continue
        marks = {lang: sorted(re.findall(r"\{(\w+)\}", d[lang])) for lang in ("ja", "en")}
        if marks["ja"] != marks["en"]:
            errors.append(f"policy sentence '{sid}' uses different placeholders in ja and en")
        if not set(marks["ja"]) <= POLICY_PLACEHOLDERS:
            errors.append(f"policy sentence '{sid}' uses a placeholder the draft does not fill")
    ids = set()
    for d in requirements:
        rid = d.get("id", "?")
        if rid in ids:
            errors.append(f"policy requirement '{rid}' is listed twice")
        ids.add(rid)
        if d.get("store") not in ("apple", "google"):
            errors.append(f"policy requirement '{rid}' has store '{d.get('store')}', must be apple or google")
        if not str(d.get("source_url") or "").startswith("https://"):
            errors.append(f"policy requirement '{rid}' has a source_url that is not an https address")
        status = d.get("status")
        if status not in ("verified", "unverified"):
            errors.append(f"policy requirement '{rid}' has status '{status}', must be verified or unverified")
        elif status == "unverified" and any(k in d for k in ("fact", "verified_on")):
            errors.append(f"policy requirement '{rid}' is unverified but states a fact or a read date")
        elif status == "verified":
            if not str(d.get("fact") or "").strip():
                errors.append(f"policy requirement '{rid}' needs a fact")
            if not str(d.get("source_note") or "").strip():
                errors.append(f"policy requirement '{rid}' needs a source_note saying what was read")
            day = parse_day(d.get("verified_on"))
            if not day:
                errors.append(f"policy requirement '{rid}' needs verified_on as YYYY-MM-DD")
            elif day > today:
                errors.append(f"policy requirement '{rid}' has verified_on {day} in the future")
            elif (today - day).days > SOURCE_STALE_DAYS:
                warnings.append(f"policy requirement '{rid}' source was last read {(today - day).days} days ago on {day}. Re-read {d['source_url']}")


LOOKUP_FACTS = os.environ.get("LOOKUP_FACTS_FILE", os.path.join(ROOT, "data", "store-lookup-facts.json"))


def validate_lookup_facts():
    """What the operator's pages state about the public lookup. A verified fact carries the day it was read; an
    unverified one states nothing, so the code can tell a documented behaviour from an observed one."""
    try:
        with open(LOOKUP_FACTS, encoding="utf-8") as f:
            entries = json.load(f)["lookup_facts"]
        if not isinstance(entries, list) or not all(isinstance(d, dict) for d in entries):
            raise ValueError("lookup_facts must be a list of objects")
    except Exception as e:
        errors.append(f"Failed to parse store-lookup-facts.json: {e}")
        return
    today = datetime.datetime.now(datetime.timezone.utc).date()
    seen_ids = set()
    for d in entries:
        did = d.get("id", "?")
        if did in seen_ids:
            errors.append(f"lookup fact '{did}' is listed twice")
        seen_ids.add(did)
        for key in ("id", "status", "title", "source_url"):
            if not str(d.get(key) or "").strip():
                errors.append(f"lookup fact '{did}' is missing {key}")
        if not str(d.get("source_url") or "").startswith("https://"):
            errors.append(f"lookup fact '{did}' has a source_url that is not an https address")
        status = d.get("status")
        if status not in ("verified", "unverified"):
            errors.append(f"lookup fact '{did}' has status '{status}', must be verified or unverified")
        elif status == "unverified" and any(k in d for k in ("fact", "endpoint", "verified_on")):
            errors.append(f"lookup fact '{did}' is unverified but states a fact, an endpoint or a read date")
        elif status == "verified":
            for key in ("fact", "source_note"):
                if not str(d.get(key) or "").strip():
                    errors.append(f"lookup fact '{did}' needs {key}")
            if "endpoint" in d and not str(d["endpoint"]).startswith("https://"):
                errors.append(f"lookup fact '{did}' has an endpoint that is not an https address")
            day = parse_day(d.get("verified_on"))
            if not day:
                errors.append(f"lookup fact '{did}' needs verified_on as YYYY-MM-DD")
            elif day > today:
                errors.append(f"lookup fact '{did}' has verified_on {day} in the future")
            elif (today - day).days > SOURCE_STALE_DAYS:
                warnings.append(f"lookup fact '{did}' source was last read {(today - day).days} days ago on {day}. Re-read {d['source_url']}")
    by_id = {d.get("id"): d for d in entries}
    asked = by_id.get("APPLE-LOOKUP-BY-ID", {})
    if asked.get("status") == "verified" and not asked.get("endpoint"):
        errors.append("lookup fact 'APPLE-LOOKUP-BY-ID' needs the endpoint published-check asks")


APP_PREVIEW_SPECS = os.environ.get("APP_PREVIEW_SPECS_FILE", os.path.join(ROOT, "data", "store-app-preview-specs.json"))


def validate_app_preview_specs():
    """The app preview limits, codecs and accepted resolutions each name the operator's page. A verified one carries the
    day it was read; an unverified one states no value."""
    try:
        with open(APP_PREVIEW_SPECS, encoding="utf-8") as f:
            data = json.load(f)
        groups = [("limits", [data["limits"]], ("extensions", "max_megabytes", "min_seconds", "max_seconds", "max_per_size_and_language")),
                  ("codec", data["codecs"], ("fourcc", "extensions")), ("resolution", data["resolutions"], ("sizes",)),
                  ("audio", data.get("audio", []), ("video_fourcc", "codecs", "sample_rates", "channel_layouts"))]
    except Exception as e:
        errors.append(f"Failed to parse store-app-preview-specs.json: {e}")
        return
    today = datetime.datetime.now(datetime.timezone.utc).date()
    seen_ids = set()

    def whole(value):
        return type(value) is int and value > 0

    for label, entries, values in groups:
        for d in entries:
            did = d.get("id", "?")
            if did in seen_ids:
                errors.append(f"app preview {label} '{did}' is listed twice")
            seen_ids.add(did)
            for key in ("id", "status", "title", "source_url"):
                if not str(d.get(key) or "").strip():
                    errors.append(f"app preview {label} '{did}' is missing {key}")
            if not str(d.get("source_url") or "").startswith("https://"):
                errors.append(f"app preview {label} '{did}' has a source_url that is not an https address")
            status = d.get("status")
            if status not in ("verified", "unverified"):
                errors.append(f"app preview {label} '{did}' has status '{status}', must be verified or unverified")
            elif status == "unverified" and any(k in d for k in (*values, "verified_on")):
                errors.append(f"app preview {label} '{did}' is unverified but states a value or a read date")
            elif status == "verified":
                extensions = d.get("extensions")
                if "extensions" in values and (not isinstance(extensions, list) or not extensions
                                               or any(not re.fullmatch(r"\.[a-z0-9]+", str(x)) for x in extensions)):
                    errors.append(f"app preview {label} '{did}' needs extensions such as .mov")
                if label == "limits":
                    if not all(whole(d.get(k)) for k in values[1:]):
                        errors.append(f"app preview limits '{did}' needs whole numbers for its limits")
                    elif d["min_seconds"] > d["max_seconds"]:
                        errors.append(f"app preview limits '{did}' has a minimum length above its maximum")
                if label == "codec":
                    if not re.fullmatch(r"[\x20-\x7e]{4}", str(d.get("fourcc") or "")):
                        errors.append(f"app preview codec '{did}' needs a four-character code")
                    if not str(d.get("fourcc_source_url") or "").startswith("https://"):
                        errors.append(f"app preview codec '{did}' needs fourcc_source_url, the page naming its code")
                if label == "audio":
                    codecs = d.get("codecs")
                    if d.get("video_fourcc") not in {c.get("fourcc") for c in data["codecs"]}:
                        errors.append(f"app preview audio '{did}' names a video_fourcc no codec entry has")
                    if (not isinstance(codecs, list) or not codecs
                            or any(not re.fullmatch(r"[\x20-\x7e]{4}", str(c)) for c in codecs)):
                        errors.append(f"app preview audio '{did}' needs codecs as four-character codes")
                    rates, layouts = d.get("sample_rates"), d.get("channel_layouts")
                    if not isinstance(rates, list) or not rates or not all(whole(r) for r in rates):
                        errors.append(f"app preview audio '{did}' needs sample_rates in whole hertz")
                    if (not isinstance(layouts, list) or not layouts
                            or any(not isinstance(l, list) or not l or not all(whole(n) for n in l) for l in layouts)):
                        errors.append(f"app preview audio '{did}' needs channel_layouts as lists of channel counts per track")
                if label == "resolution":
                    sizes = d.get("sizes")
                    if d.get("kind") not in ("iphone", "ipad", "mac", "tv", "vision"):
                        errors.append(f"app preview resolution '{did}' has kind '{d.get('kind')}'")
                    if (not isinstance(sizes, list) or not sizes
                            or any(not isinstance(s, list) or len(s) != 2 or not all(whole(n) for n in s) for s in sizes)):
                        errors.append(f"app preview resolution '{did}' needs sizes as a list of [width, height] in whole pixels")
                    elif len({tuple(s) for s in sizes}) != len(sizes):
                        errors.append(f"app preview resolution '{did}' lists a size twice")
                if not str(d.get("source_note") or "").strip():
                    errors.append(f"app preview {label} '{did}' needs a source_note saying what was read")
                day = parse_day(d.get("verified_on"))
                if not day:
                    errors.append(f"app preview {label} '{did}' needs verified_on as YYYY-MM-DD")
                elif day > today:
                    errors.append(f"app preview {label} '{did}' has verified_on {day} in the future")
                elif (today - day).days > SOURCE_STALE_DAYS:
                    warnings.append(f"app preview {label} '{did}' source was last read {(today - day).days} days ago on {day}. Re-read {d['source_url']}")


UPDATE_CHECKS = os.environ.get("UPDATE_CHECKS_FILE", os.path.join(ROOT, "data", "update-checks.json"))


def validate_update_checks():
    """Update checks. a store claim names its page and the day it was read, or states neither."""
    try:
        with open(UPDATE_CHECKS, encoding="utf-8") as f:
            entries = json.load(f)["checks"]
    except Exception as e:
        errors.append(f"Failed to parse update-checks.json: {e}")
        return
    today = datetime.datetime.now(datetime.timezone.utc).date()
    seen = set()
    for d in entries:
        did = d.get("id", "?")
        if did in seen:
            errors.append(f"update check '{did}' is listed twice")
        seen.add(did)
        for key in ("id", "who", "title", "how"):
            if not str(d.get(key) or "").strip():
                errors.append(f"update check '{did}' is missing {key}")
        if d.get("who") not in ("browser", "device", "source", "person"):
            errors.append(f"update check '{did}' has who '{d.get('who')}'")
        platforms = d.get("platforms")
        if not platforms or set(platforms) - {"ios", "android", "macos"}:
            errors.append(f"update check '{did}' needs platforms from ios, android, macos")
        if ("source_url" in d) != ("verified_on" in d):
            errors.append(f"update check '{did}' needs both source_url and verified_on, or neither")
        elif "source_url" in d:
            day = parse_day(d["verified_on"])
            if not str(d["source_url"]).startswith("https://"):
                errors.append(f"update check '{did}' has a source_url that is not an https address")
            if not day or day > today:
                errors.append(f"update check '{did}' needs a past verified_on as YYYY-MM-DD")
            elif (today - day).days > SOURCE_STALE_DAYS:
                warnings.append(f"update check '{did}' source was last read {(today - day).days} days ago. Re-read {d['source_url']}")


SUBMISSION_FACTS = os.environ.get("SUBMISSION_FACTS_FILE", os.path.join(ROOT, "data", "store-submission-facts.json"))


def validate_submission_facts():
    """A verified fact carries what was read and when; an unverified one states no fact, only the open question."""
    try:
        with open(SUBMISSION_FACTS, encoding="utf-8") as f:
            entries = json.load(f)["facts"]
    except Exception as e:
        errors.append(f"Failed to parse store-submission-facts.json: {e}")
        return
    today = datetime.datetime.now(datetime.timezone.utc).date()
    seen_ids = set()
    for d in entries:
        did = d.get("id", "?")
        if did in seen_ids:
            errors.append(f"submission fact '{did}' is listed twice")
        seen_ids.add(did)
        if d.get("store") not in ("apple", "android"):
            errors.append(f"submission fact '{did}' has store '{d.get('store')}', must be apple or android")
        if not str(d.get("source_url") or "").startswith("https://"):
            errors.append(f"submission fact '{did}' has a source_url that is not an https address")
        status = d.get("status")
        if status == "unverified":
            if d.get("fact") or "verified_on" in d or not str(d.get("open_question") or "").strip():
                errors.append(f"submission fact '{did}' is unverified: state only the open question")
        elif status != "verified":
            errors.append(f"submission fact '{did}' has status '{status}', must be verified or unverified")
        else:
            if not str(d.get("fact") or "").strip() or not str(d.get("source_note") or "").strip():
                errors.append(f"submission fact '{did}' needs a fact and a source_note")
            day = parse_day(d.get("verified_on"))
            if not day or day > today:
                errors.append(f"submission fact '{did}' needs verified_on as YYYY-MM-DD, not in the future")
            elif (today - day).days > SOURCE_STALE_DAYS:
                warnings.append(f"submission fact '{did}' source was last read {(today - day).days} days ago on {day}. Re-read {d['source_url']}")


def check_versions():
    """VERSION, both data files and CITATION.cff must name the same release."""
    vfile = os.environ.get("VERSION_FILE", os.path.join(ROOT, "VERSION"))
    try:
        with open(vfile, encoding="utf-8") as f:
            want = f.read().strip()
    except OSError:
        errors.append(f"VERSION file not found at {vfile}")
        return
    for name in ("rejection-patterns.json", "regulatory-deadlines.json", "store-lead-times.json", "store-id-rules.json", "pages-hosting.json", "store-contacts.json", "store-submission-facts.json", "store-distribution-regions.json", "store-screenshot-sizes.json", "store-play-screenshot-rules.json", "store-creative-assets.json", "store-screenshot-composition.json", "listing-vocabulary.json", "store-app-preview-specs.json", "store-lookup-facts.json", "policy-sentences.json", "store-locales.json", "play-account-restrictions.json", "health-declaration-terms.json", "dependency-declarations.json", "guard-purpose-strings.json"):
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
