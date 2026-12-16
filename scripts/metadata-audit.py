#!/usr/bin/env python3
"""
Metadata audit + autofix for App Store Connect and Google Play listings.

This is the live-listing layer. A large share of rejections live in the store
metadata (name, subtitle, keywords, description, promotional text, review notes,
URLs), not the code. This tool audits a pulled metadata directory or explicit
fields against the metadata-class rejection patterns, then can propose fixes and
re-validate.

Pull the metadata first (Apple):
    brew install asc
    asc metadata pull --app "<APP_ID>" --version "<VERSION>" --dir ./metadata
Or point at a fastlane metadata/ directory. Google Play metadata can be exported
from the Play Console or the Play Developer API and placed in the same dir.

Usage:
    metadata-audit.py <metadata-dir>            audit a directory
    metadata-audit.py --name "..." --keywords "..." --description "..."   audit fields
    metadata-audit.py <dir> --propose           write <dir>/.metadata-fixes.md with suggested fixes
    metadata-audit.py <dir> --check-urls        also HEAD-check URLs (needs network)
    metadata-audit.py <dir> --release-check     also exit 3 when a URL check could not be verified
    metadata-audit.py <dir> --platform google   use the Google Play limits and rules (default apple)
    metadata-audit.py <dir> --claims-from copy.txt   also list the counts a screenshot manuscript states (repeatable;
                                                     a screenshot_captions.json is read as its captions)

Counts such as "102 samples" or "5 languages" in a listing field or in a --claims-from file are listed as low
BOTH-LISTING-COUNT-CLAIM findings. They are claims to check against the source by hand, never a verdict, and
they never change the exit code.

A directory audit also lists what makes a listing hard to find or to understand, as low BOTH-LISTING-WEAK findings: an
empty subtitle or keyword field, a keyword field less than half used, a keyword already in the name or subtitle or
repeated, another company's app name in the keywords, a short description, and a full description that opens with the
short one. They are advice on the listing, not a rejection risk, and never change the exit code.

Every locale folder is audited on its own and each finding names its locale. Then the locales of one listing
are compared: a field that holds the same text as a locale of another language (en-US and ja, not en-US and en-GB)
is listed as a low BOTH-LISTING-UNTRANSLATED finding on the later locale. The name, review notes, URLs and the
contact email are left out, and so is text with no letter (a version number). It never changes the exit code.
A folder named android in the path is audited with the Google rules unless
--platform is given.

A directory audit reads only listing-shaped files: .txt files named after a listing field (name.txt,
keywords.txt, ...) and JSON files whose keys are mostly listing fields (camelCase keys such as promotionalText
count). Dependency and build folders (node_modules, Pods, build, vendor, hidden folders, ...) and project files
such as package.json are never read, so an app folder with no pulled listing is reported as not audited.

Text is read as UTF-8 with or without a BOM and NFC-normalized before anything is counted. Apple counts keywords
in bytes (100 bytes, read on Apple's page on 2026-12-13), counted here as UTF-8. The words the audit looks for
(ranking and price claims, future promises, other platforms, subscription wording, profanity) are in
data/listing-vocabulary.json, in English and Japanese, matched after NFKC and lower-casing; if that file cannot
be read the audit stops with NOT CHECKED and exit 1, never a pass.

Directory audits check required listing fields; explicit fields are a partial audit.
Neither mode verifies submission readiness or manual checklist evidence.
Exit codes: 0 no critical or high finding, 1 nothing was audited (an empty folder, a bad argument, or the word
list could not be read), 2 a critical or high finding. With --release-check, 3 also means URL reachability could
not be verified.
"""

import itertools
import os
import sys
import re
import json
import glob
import unicodedata
from urllib.parse import urlparse

# App Store Connect limits, read on 2026-12-13 at developer.apple.com/help/app-store-connect/reference/app-information/
# platform-version-information (keywords "up to 100 bytes", promotional text 170, description 4000 characters) and
# .../app-and-compliance-information (name 30, subtitle 30 characters). delivery/listing_copy.py holds the same.
FIELD_LIMITS = {
    "name": 30,
    "subtitle": 30,
    "keywords": 100,
    "promotional_text": 170,
    "description": 4000,
}
# Apple states the keyword limit in bytes. Which encoding it counts is not on the page; UTF-8 is Launch Tower's reading,
# so a Japanese keyword list holds about 33 characters.
BYTE_LIMITED = {"keywords"}
# Google Play listing limits, verified 2026-10-15 at support.google.com/googleplay/android-developer/answer/9859152
GOOGLE_FIELD_LIMITS = {"name": 30, "short_description": 80, "description": 4000}
PLATFORMS = ("apple", "google")
APPLE_STD_EULA = "apple.com/legal/internet-services/itunes/dev/stdeula"
URL_FIELDS = ("privacy_url", "support_url", "marketing_url", "terms_url")
# fastlane / asc field file name aliases -> canonical field
ALIASES = {
    "name": "name",
    "title": "name",
    "app_name": "name",
    "subtitle": "subtitle",
    "keywords": "keywords",
    "description": "description",
    "full_description": "description",
    "promotional_text": "promotional_text",
    "promo_text": "promotional_text",
    "short_description": "promotional_text",
    "release_notes": "release_notes",
    "whats_new": "release_notes",
    "review_notes": "review_notes",
    "notes": "review_notes",
    "privacy_url": "privacy_url",
    "privacy_policy_url": "privacy_url",
    "support_url": "support_url",
    "marketing_url": "marketing_url",
    "terms_url": "terms_url",
    "eula_url": "terms_url",
    "license_agreement_url": "terms_url",
    "contact_email": "contact_email",
    "email": "contact_email",
}
# On Google Play short_description is its own 80 char field, not Apple promotional text.
GOOGLE_ALIASES = dict(ALIASES, short_description="short_description")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VOCABULARY_FILE = os.path.join(ROOT, "data", "listing-vocabulary.json")
VOCABULARY_GROUPS = ("ranking", "future", "other_platforms", "subscription", "terms_words", "curse", "popular_apps")
# Fields a person writes for review or that hold an address, not listing text a customer reads.
NOT_LISTING_TEXT = {"review_notes", "contact_email", *URL_FIELDS}
# Folders that hold dependencies, build output or tool state, never a pulled listing.
SKIP_DIRS = {"node_modules", "pods", "carthage", "build", "deriveddata", "vendor", "venv", "__pycache__", "dist",
             "bower_components", "xcuserdata"}
# Project files whose keys (name, description) look like listing fields but are not a listing.
NOT_LISTING_JSON = {"package.json", "package-lock.json", "app.json", "composer.json", "tsconfig.json",
                    "jsconfig.json", "bower.json", "manifest.json", "deno.json", "jsr.json", "lerna.json",
                    "project.json", "eas.json", "firebase.json", "google-services.json", "contents.json"}


class VocabularyError(RuntimeError):
    """data/listing-vocabulary.json is missing or broken, so the listing cannot be checked."""


_VOCABULARY = None


def normalized(text):
    """NFKC and lower case: full-width letters and digits read as ASCII, the form the word list is written in."""
    return unicodedata.normalize("NFKC", text or "").lower()


def nfkc(text):
    """NFKC with the case kept, the form text is matched in: lowering can change a string's length (Turkish İ), and a
    change of case is what separates words written without a space (PDFfree, FreeToUse, AndroidTV)."""
    return unicodedata.normalize("NFKC", text or "")


def load_vocabulary(path=None):
    """The word groups of data/listing-vocabulary.json, each a tuple of normalized words. Raises VocabularyError."""
    path = path or VOCABULARY_FILE
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise VocabularyError(f"{path} could not be read ({exc.__class__.__name__})") from None
    groups = data.get("groups") if isinstance(data, dict) else None
    out = {}
    for name in VOCABULARY_GROUPS:
        group = groups.get(name) if isinstance(groups, dict) else None
        terms = group.get("terms") if isinstance(group, dict) else None
        if not isinstance(terms, list) or not terms or not all(isinstance(t, str) and t.strip() for t in terms):
            raise VocabularyError(f"{path} has no word list for '{name}'")
        out[name] = tuple(normalized(t) for t in terms)
    return out


def vocabulary():
    global _VOCABULARY
    if _VOCABULARY is None:
        _VOCABULARY = load_vocabulary()
    return _VOCABULARY


_TERM_RES = {}

# Names of platforms and services match wherever they are written (Androidgeräte, AndroidTV).
BRAND_GROUPS = ("other_platforms",)
# These only widen a rule to another wording, so they match whole words only.
STRICT_GROUPS = ("subscription", "terms_words")
# Brand names that also sit inside an everyday phrase ("display store"), so they need a word break before them.
NEEDS_BREAK_BEFORE = ("play store", "playstore", "playストア")
# A word this long also matches its inflections and attached forms (future releases, Placeholdertext).
LONG_TERM = 8


def term_re(term):
    """An ASCII letter or digit at either end of the word must not touch another one. A Japanese word may sit inside
    a longer phrase."""
    found = _TERM_RES.get(term)
    if found is None:
        head = r"(?<![a-z0-9])" if term[:1].isascii() and term[:1].isalnum() else ""
        tail = r"(?![a-z0-9])" if term[-1:].isascii() and term[-1:].isalnum() else ""
        found = _TERM_RES[term] = re.compile(head + re.escape(term) + tail)
    return found


def _breaks(outside, inside):
    """True when the characters on the two sides of a match's edge belong to different words: the outer one is not an
    ASCII letter, or the case changes between them."""
    if not (outside.isascii() and outside.isalpha()):
        return True
    return outside.isupper() != inside.isupper()


def mentions(text, term, brand=False):
    """True when text says term. Short everyday words (free, top app) must stand alone, where a change of case also
    ends a word; long words and brand names match inside a longer one. A number never matches part of a longer number
    ("0円" is not in "100円", "#1" is not in "#10")."""
    raw = nfkc(text)
    loose = brand or len(term) >= LONG_TERM
    first, last = term[:1], term[-1:]
    for m in re.finditer(re.escape(term), raw, re.IGNORECASE):
        i, j = m.start(), m.end()
        before, after = raw[i - 1:i], raw[j:j + 1]
        if first.isascii() and first.isalnum() and (not loose or term in NEEDS_BREAK_BEFORE):
            if first.isdigit():
                if before.isdigit():
                    continue
            elif not _breaks(before, raw[i]):
                continue
        if last.isascii() and last.isdigit() and after.isdigit():
            continue
        if last.isascii() and last.isalpha() and not loose and not _breaks(after, raw[j - 1]):
            continue
        return True
    return False


def has_todo(text, field):
    """An upper-case TODO is a leftover wherever it stands (TODO123, TODOreplace). In lower or mixed case it counts
    only at the start of a line, so 'Todos los usuarios' and a to-do list app are not flagged."""
    raw = nfkc(text)
    for m in re.finditer("TODO", raw):
        i, j = m.start(), m.end()
        if _breaks(raw[i - 1:i], "T") and _breaks(raw[j:j + 1], "O"):
            return True
    if field == "review_notes":
        return bool(re.search(r"(?m)^[ \t]*todo\b", raw.lower()))
    return bool(re.search(r"(?m)^[ \t]*todo(?:[ \t]*[:.!-].*)?[ \t]*$", raw.lower()))


def find_terms(text, group):
    """The words of one vocabulary group found in text, in the list's order."""
    words = vocabulary()[group]
    if group in STRICT_GROUPS:
        low = normalized(text)
        return [term for term in words if term_re(term).search(low)]
    return [term for term in words if mentions(text, term, brand=group in BRAND_GROUPS)]


NEGATIVE_APPLE = ["ios bug", "apple bug", "broken on ios", "fix for ios bug"]
PLACEHOLDER = [
    "lorem ipsum",
    "placeholder",
    "todo",
    "fixme",
    "test data",
    "dummy",
    "example.com",
]
CHINA_AI = ["chatgpt", "openai", "gemini", "claude", "anthropic", "copilot"]


# The six sections templates/REVIEW-NOTES-TEMPLATE.md asks for. A section counts as covered when its heading or a
# close synonym appears, in English or Japanese. This is a keyword check, so it cannot judge the quality of an answer
# and cannot confirm that a recording exists.
REVIEW_SECTIONS = (
    ("screen recording", ("screen recording", "recording", "demo video", "video", "画面録画", "録画", "動画")),
    ("app purpose", ("purpose", "problem", "value", "目的", "用途", "概要")),
    ("access instructions and test credentials", (
        "access", "credential", "test account", "demo account", "sign in", "sign-in", "login", "log in", "steps",
        "how to", "no account", "アクセス", "ログイン", "サインイン", "アカウント", "手順", "使い方")),
    ("external services", ("external service", "third-party", "third party", "services", "外部サービス", "外部", "サードパーティ")),
    ("regional differences", ("region", "country", "countries", "worldwide", "locale", "地域", "国")),
    ("regulated industry documentation", (
        "regulated", "licen", "authorization", "authorisation", "not applicable", "n/a", "規制", "許可", "免許",
        "認可", "該当なし", "非該当", "該当しません")),
)


def missing_review_sections(notes):
    text = (notes or "").lower()
    return [name for name, words in REVIEW_SECTIONS if not any(word in text for word in words)]


# A count written in the listing or on a screenshot ("102 samples") is a claim about the source that nobody checks
# once the source changes. The audit cannot count the source, so it lists each claim to check, never a verdict.
CLAIM_FIELDS = ("name", "subtitle", "promotional_text", "short_description", "description", "release_notes")
_COUNT_JA = ("本", "個", "種類", "種", "件", "語", "言語", "曲", "人", "枚", "冊", "問", "か国", "カ国", "ヶ国", "通り",
             "パターン", "ステップ", "機能", "テンプレート", "サンプル", "スクリプト", "テーマ", "ウィジェット", "プリセット")
_COUNT_EN = ("samples?", "scripts?", "templates?", "languages?", "themes?", "widgets?", "items?", "features?",
             "presets?", "examples?", "apps?", "songs?", "tracks?", "levels?", "sounds?", "recipes?", "exercises?",
             "questions?", "words?", "games?", "countries", "tools?", "styles?", "filters?", "fonts?", "colors?")
CLAIM_RE = re.compile(
    r"(?<![\d.,])(\d[\d,]*)\s*(\+|以上|超)?\s*(?:(" + "|".join(map(re.escape, _COUNT_JA)) + r")"
    r"|((?:[A-Za-z-]+\s+){0,2}(?:" + "|".join(_COUNT_EN) + r")\b))",
    re.IGNORECASE,
)


def numeric_claims(text):
    """Counts the text states, as 'N unit' strings in the order they appear, without duplicates."""
    found = []
    for m in CLAIM_RE.finditer(unicodedata.normalize("NFKC", text or "")):
        unit = (m.group(3) or m.group(4) or "").strip()
        claim = f"{m.group(1)}{m.group(2) or ''} {unit}" if m.group(4) else f"{m.group(1)}{m.group(2) or ''}{unit}"
        if claim not in found:
            found.append(claim)
    return found


def add_claim_finding(findings, field, claims, where):
    add(
        findings,
        "low",
        "BOTH-LISTING-COUNT-CLAIM",
        field,
        f"{where} states counts to check against the source: " + "; ".join(claims),
        "Count the real number in the app or its data and make the text match. A count that drifted from the source "
        "(a '102 samples' image over 96 real ones) is a false claim the store can reject. Re-check after each release",
    )


def add(findings, sev, rule, field, msg, fix):
    findings.append(
        {"severity": sev, "rule": rule, "field": field, "message": msg, "fix": fix}
    )


def url_syntax_ok(u):
    """True when u is an http or https URL with a host."""
    u = (u or "").strip()
    try:
        p = urlparse(u)
        host = p.hostname
    except ValueError:
        return False
    return p.scheme in ("http", "https") and bool(host) and " " not in u


def is_terms_url(u):
    low = (u or "").lower()
    if not url_syntax_ok(low):
        return False
    p = urlparse(low)
    # Apple's standard EULA counts only as that page itself, never as text inside another URL.
    if p.netloc in ("apple.com", "www.apple.com") and p.path.startswith("/" + APPLE_STD_EULA.split("/", 1)[1]):
        return True
    if "privacy" in p.path:
        return False
    return bool(
        re.search(
            r"(^|[^a-z])(terms|eula|conditions|licen[cs]e)|(^|[^a-z])(tos|agb|legal)([^a-z]|$)",
            p.path,
        )
    )


def has_emoji(s):
    for ch in s:
        o = ord(ch)
        if (
            0x1F000 <= o <= 0x1FAFF
            or 0x2600 <= o <= 0x27BF
            or 0x2190 <= o <= 0x21FF
            or o in (0x2122, 0x2B50, 0xFE0F)
        ):
            return True
    return False


def lc(s):
    return (s or "").lower()


_KEYWORD_MARKS_RE = re.compile(r"[\u0307\u0640\u064b-\u065f\u0670\u06d6-\u06ed]")


def _norm_kw_text(s):
    return _KEYWORD_MARKS_RE.sub("", unicodedata.normalize("NFC", (s or "").lower()))


def _char_script(ch):
    if not ch.isalpha():
        return None
    if ch.isascii():
        return "LATIN"
    o = ord(ch)
    if (
        0x3040 <= o <= 0x30FF
        or 0x31F0 <= o <= 0x31FF
        or 0x3400 <= o <= 0x4DBF
        or 0x4E00 <= o <= 0x9FFF
        or 0xF900 <= o <= 0xFAFF
        or 0xFF66 <= o <= 0xFF9F
        or 0xAC00 <= o <= 0xD7AF
        or 0x1100 <= o <= 0x11FF
        or 0x3130 <= o <= 0x318F
        or 0xFFA0 <= o <= 0xFFDC
        or 0x20000 <= o <= 0x323AF
        or o in (0x3005, 0x3006)
    ):
        return "CJK"
    name = unicodedata.name(ch, "")
    if name.startswith(("LATIN ", "FULLWIDTH LATIN ")):
        return "LATIN"
    return name.split(" ", 1)[0] or "OTHER"


def _name_words(s):
    """Extract 3+ letter tokens from name/subtitle, splitting at script boundaries (e.g. PDF阅读器, PDFリーダー)."""
    words = set()
    buf = []
    letters = 0
    prev_script = None
    for ch in _norm_kw_text(s):
        sc = _char_script(ch)
        if sc is None:
            if buf and unicodedata.category(ch).startswith("M"):
                buf.append(ch)
                continue
            if letters >= 3:
                words.add("".join(buf))
            buf = []
            letters = 0
            prev_script = None
        elif sc == prev_script or prev_script is None:
            buf.append(ch)
            letters += 1
            prev_script = sc
        else:
            if letters >= 3:
                words.add("".join(buf))
            buf = [ch]
            letters = 1
            prev_script = sc
    if letters >= 3:
        words.add("".join(buf))
    return words


def text_findings(findings, fields, apple=True, decorated=("name", "subtitle")):
    """The wording rules every listing text goes through, appended to findings in a fixed order: decoration (emoji,
    ranking or price words, ALL CAPS) in the `decorated` fields, then, on Apple, other platforms, future functionality
    and negative Apple references in every field, then placeholder text and profanity in every field. Screenshot
    captions (delivery/compose.py) go through the same function, so the rules live here only. The words come from
    data/listing-vocabulary.json; raises VocabularyError when it cannot be read."""
    # decoration in name / subtitle (or the fields given)
    for f in decorated:
        v = fields.get(f, "")
        if v and has_emoji(v):
            add(
                findings,
                "medium",
                "BOTH-METADATA-DECORATION",
                f,
                f"{f} contains an emoji",
                f"Remove emoji from {f}",
            )
        for r in find_terms(v, "ranking"):
            add(
                findings,
                "high",
                "BOTH-METADATA-DECORATION",
                f,
                f"{f} contains a ranking or price claim ({r})",
                f"Remove ranking and price claims from {f}",
            )
        words = [w for w in re.findall(r"[A-Za-z]{3,}", unicodedata.normalize("NFKC", v)) if w.isupper()]
        if len(words) >= 2:
            add(
                findings,
                "medium",
                "BOTH-METADATA-DECORATION",
                f,
                f"{f} uses ALL CAPS words",
                f"Use normal case in {f} except a real brand",
            )

    # Listing text only: review notes may explain an Android version to the reviewer, and a URL is not text.
    text_fields = [(f, v) for f, v in fields.items() if f not in NOT_LISTING_TEXT and isinstance(v, str)]

    # other platform mentions (Apple side only, an Android listing may say Android)
    for f, v in text_fields if apple else ():
        for term in find_terms(v, "other_platforms"):
            add(
                findings,
                "high",
                "APPLE-2.3-CROSS-PLATFORM-REFERENCE",
                f,
                f"{f} mentions another platform ({term})",
                f"Remove the reference to {term} from {f}",
            )

    # future functionality
    for f, v in text_fields if apple else ():
        for term in find_terms(v, "future"):
            add(
                findings,
                "medium",
                "APPLE-2.3-FUTURE-FUNCTIONALITY",
                f,
                f"{f} promises future functionality ({term})",
                "Describe only what the build does today",
            )

    # negative apple sentiment
    for f, v in fields.items() if apple else ():
        for term in NEGATIVE_APPLE:
            if mentions(v, term):
                add(
                    findings,
                    "medium",
                    "APPLE-2.3-NEGATIVE-APPLE-SENTIMENT",
                    f,
                    f"{f} references an iOS bug or Apple negatively",
                    "Remove negative Apple references",
                )

    # placeholder / test
    for f, v in fields.items():
        for term in PLACEHOLDER:
            found = has_todo(v, f) if term == "todo" else mentions(v, term)
            if found:
                add(
                    findings,
                    "high",
                    "BOTH-PLACEHOLDER",
                    f,
                    f"{f} contains placeholder text ({term})",
                    "Replace placeholder with real content",
                )

    # curse words
    for f, v in fields.items():
        for term in find_terms(v, "curse"):
            add(
                findings,
                "high",
                "APPLE-2.3-CURSE-WORD",
                f,
                f"{f} contains profanity",
                "Remove profanity from the listing",
            )
    return findings


def audit_fields(fields, check_urls=False, platform="apple", require_listing=False, require_review_notes=False):
    """Findings for one listing. Raises VocabularyError when data/listing-vocabulary.json cannot be read."""
    vocabulary()
    # A BOM or decomposed (NFD) text would inflate every count and hide words, so values are NFC first.
    fields = {k: unicodedata.normalize("NFC", v).replace("\ufeff", "") if isinstance(v, str) else v
              for k, v in fields.items()}
    findings = []
    apple = platform == "apple"
    notes = fields.get("review_notes", "").strip()
    if apple and (notes or require_review_notes):
        absent = missing_review_sections(notes)
        if absent:
            add(
                findings,
                "high",
                "APPLE-2.1-REVIEW-NOTES-INCOMPLETE",
                "review_notes",
                ("review notes are missing or empty for a first submission"
                 if not notes else "review notes do not cover: " + ", ".join(absent)),
                "Fill all six sections of templates/REVIEW-NOTES-TEMPLATE.md in the App Review notes. "
                "The check looks for each section's heading or a close synonym, so use the template headings",
            )
    for field in CLAIM_FIELDS:
        claims = numeric_claims(fields.get(field, ""))
        if claims:
            add_claim_finding(findings, field, claims, f"The {field}")
    name = fields.get("name", "")
    subtitle = fields.get("subtitle", "")
    keywords = fields.get("keywords", "")

    # A directory represents a listing, while explicit fields may intentionally be partial.
    if require_listing:
        required = ("name", "description") if apple else ("name", "short_description", "description")
        for field in required:
            if not fields.get(field, "").strip():
                add(
                    findings,
                    "high",
                    "BOTH-MISSING-REQUIRED-METADATA",
                    field,
                    f"{field} is missing or empty; this directory cannot be audited as a complete {platform} listing",
                    f"Pull the complete listing or add the real {field} value for this locale, then audit the directory again",
                )

    # char limits; Apple's keyword limit is in bytes
    for f, limit in (FIELD_LIMITS if apple else GOOGLE_FIELD_LIMITS).items():
        v = fields.get(f, "")
        in_bytes = apple and f in BYTE_LIMITED
        size = len(v.encode("utf-8")) if in_bytes else len(v)
        if v and size > limit:
            add(
                findings,
                "high",
                "BOTH-METADATA-DECORATION",
                f,
                f"{f} is {size} bytes in UTF-8, over the {limit} byte limit" if in_bytes
                else f"{f} is {size} chars, over the {limit} limit",
                f"Trim {f} to {limit} bytes or fewer. A Japanese character takes 3 bytes" if in_bytes
                else f"Trim {f} to {limit} characters or fewer",
            )

    text_findings(findings, fields, apple)

    # keywords formatting (Apple only, Google Play has no keywords field)
    # App Store Connect accepts ASCII (,) and Chinese/fullwidth (，) commas as separators.
    if keywords and apple:
        if re.search(r"[,\uff0c]\s", keywords):
            add(
                findings,
                "low",
                "APPLE-2.3-KEYWORD-FORMAT",
                "keywords",
                "keywords field has spaces after commas, which wastes the 100 byte budget",
                "Use commas with no spaces between keywords",
            )
        kw = set(
            w
            for w in re.split(r"[,\uff0c\s]+", _norm_kw_text(keywords))
            if w
        )
        dup = kw & _name_words(name + " " + subtitle)
        if dup:
            add(
                findings,
                "low",
                "APPLE-2.3-KEYWORD-FORMAT",
                "keywords",
                f"keywords repeat words already in name or subtitle ({', '.join(sorted(dup))})",
                "Drop duplicated words, the name and subtitle are already indexed",
            )

    # missing privacy policy url
    if not fields.get("privacy_url"):
        add(
            findings,
            "high",
            "BOTH-MISSING-PRIVACY-POLICY",
            "privacy_url",
            "no privacy policy URL found in the metadata",
            "Set the Privacy Policy URL in App Store Connect and the Play listing",
        )

    # URL fields must be real http or https URLs, checked before any network call
    for f in URL_FIELDS:
        v = fields.get(f, "")
        if v and not url_syntax_ok(v):
            add(
                findings,
                "high",
                "BOTH-INVALID-METADATA-URL",
                f,
                f"{f} is not an http or https URL with a host ({v[:60]})",
                f"Set {f} to a full https URL",
            )

    if apple and not fields.get("support_url"):
        add(
            findings,
            "high",
            "APPLE-MISSING-SUPPORT-URL",
            "support_url",
            "no support URL found in the metadata, App Store Connect requires one",
            "Set the Support URL in App Store Connect",
        )
    if not apple:
        email = fields.get("contact_email", "")
        if not email:
            add(
                findings,
                "medium",
                "GOOGLE-MISSING-CONTACT-EMAIL",
                "contact_email",
                "no contact email found, the Play listing requires one",
                "Set the contact email in the Play Console store listing",
            )
        elif not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email.strip()):
            add(
                findings,
                "medium",
                "GOOGLE-MISSING-CONTACT-EMAIL",
                "contact_email",
                f"contact email is not a valid address ({email[:60]})",
                "Set a working contact email in the Play Console",
            )

    # subscription terms, a real Terms or EULA URL is required, the word alone is not enough
    raw_desc = fields.get("description", "") + " " + fields.get("promotional_text", "")
    desc = lc(raw_desc)
    if apple and find_terms(raw_desc, "subscription"):
        links = re.findall(
            r"https?://[^\s)\"']+|(?:www\.)?apple\.com/legal/[^\s)\"']+",
            fields.get("description", ""),
            re.IGNORECASE,
        )
        # Apple reads the link in the description itself, so promotional text or a terms_url field never replaces it.
        has_terms = any(is_terms_url(u) for u in links) and bool(find_terms(raw_desc, "terms_words"))
        if not has_terms:
            add(
                findings,
                "high",
                "APPLE-3.1.2-MISLEADING-PRICING",
                "description",
                "subscription mentioned but no Terms of Use or EULA link in the description",
                "Add functional Terms of Use and Privacy Policy links to the description and the paywall",
            )

    # china AI references (advisory, storefront dependent, Apple only)
    for f in ("name", "subtitle", "keywords", "description") if apple else ():
        v = fields.get(f, "")
        for term in CHINA_AI:
            if mentions(v, term, brand=True):
                add(
                    findings,
                    "medium",
                    "CHINA-AI-REFERENCES",
                    f,
                    f"{f} references an external AI service ({term}), which can trigger a China storefront rejection",
                    "Remove or localize external AI references for the China storefront",
                )
                break

    # unreachable URLs
    if check_urls:
        urls = set()
        for v in fields.values():
            urls.update(re.findall(r"https?://[^\s)\"']+", v or ""))
        for u in sorted(u for u in urls if not url_syntax_ok(u)):
            add(
                findings,
                "high",
                "BOTH-UNREACHABLE-METADATA-URL",
                "url",
                f"URL is malformed: {u}",
                "Fix or remove the broken URL before submission",
            )
        for u in sorted(u for u in urls if url_syntax_ok(u)):
            ok = _url_ok(u)
            if ok is False:
                add(
                    findings,
                    "high",
                    "BOTH-UNREACHABLE-METADATA-URL",
                    "url",
                    f"URL does not load: {u}",
                    "Fix or remove the broken URL before submission",
                )
            elif ok is None:
                add(findings, "medium", "BOTH-UNREACHABLE-METADATA-URL", "url",
                    f"URL reachability could not be verified: {u}",
                    "Check the network and the local TLS trust configuration, then verify the URL from an unauthenticated client")
                findings[-1]["unverified"] = True

    return findings


# Launch Tower's own guides, not store limits: under these a listing says too little to be found or understood. Both
# stores show only the opening until the shopper taps, so the length is about having an opening and a feature list.
THIN_DESCRIPTION = 200
THIN_SHORT_DESCRIPTION = 20


def keyword_list(text):
    return [w for w in (part.strip() for part in re.split(r"[,\uff0c\u3001]", _norm_kw_text(nfkc(text)))) if w]


def strength_findings(fields, apple=True):
    """What keeps a complete listing from being found or understood, as low findings. Apple names the name, subtitle,
    keywords and primary category as what search matches, asks not to repeat words between them, and calls the first
    sentence of the description the most important (developer.apple.com/app-store/search/ and /product-page/). Google says
    shoppers may read only the first sentences and asks not to repeat the short description
    (support.google.com/googleplay/android-developer/answer/13393723). Read on 2026-12-16."""
    findings = []

    def weak(field, msg, fix):
        add(findings, "low", "BOTH-LISTING-WEAK", field, msg, fix)

    description = fields.get("description", "").strip()
    if description and len(description) < THIN_DESCRIPTION:
        weak("description", f"the description is only {len(description)} characters",
             "Open with one sentence on who the app is for and what it does, then list the main features that exist in the app")
    if not apple:
        short = fields.get("short_description", "").strip()
        if short and len(short) < THIN_SHORT_DESCRIPTION:
            weak("short_description", f"the short description is only {len(short)} of 80 characters",
                 "Say the core function and what is particular about this app in plain words")
        if short and description.startswith(short):
            weak("description", "the description opens with the short description again",
                 "Open with something the short description does not already say")
        return findings
    subtitle = fields.get("subtitle", "").strip()
    if not subtitle:
        weak("subtitle", "the subtitle is empty, and App Store search reads it",
             "Say what the app is for in up to 30 characters, with words the name does not use")
    words = keyword_list(fields.get("keywords", ""))
    if not words:
        weak("keywords", "the keyword field is empty, and App Store search reads it",
             "Add the words people would search for, separated by commas, up to 100 bytes")
        return findings
    size = len(fields["keywords"].strip().encode("utf-8"))
    if size < FIELD_LIMITS["keywords"] // 2:
        weak("keywords", f"the keyword field uses {size} of {FIELD_LIMITS['keywords']} bytes",
             "Add other words people would search for that the name and subtitle do not hold")
    repeated = sorted({w for w in words if words.count(w) > 1})
    if repeated:
        weak("keywords", f"keywords are listed twice ({', '.join(repeated)})", "Keep each keyword once")
    # A language written without spaces has no word list to compare, so the keyword itself is looked for.
    shown = _norm_kw_text(nfkc(fields.get("name", "") + "\n" + subtitle))
    held = sorted({w for w in words if len(w) >= 2 and all(_char_script(c) == "CJK" for c in w if c.isalpha()) and w in shown})
    if held:
        weak("keywords", f"the name or subtitle already holds these keywords ({', '.join(held)})",
             "Use the space for words the name and subtitle do not hold")
    own = normalized(fields.get("name", ""))
    others = [term for term in vocabulary()["popular_apps"] if term in words and term not in own]
    if others:
        weak("keywords", f"keywords name another company's app ({', '.join(others)})",
             "Remove it. Apple names competing app names and trademarks used without permission as a common rejection reason")
    return findings


def _url_ok(u):
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    for method in ("HEAD", "GET"):
        try:
            req = Request(u, method=method, headers={"User-Agent": "metadata-audit"})
            with urlopen(req, timeout=8) as r:
                return True if 200 <= r.status < 400 else None
        except HTTPError as exc:
            if method == "HEAD" and exc.code in (403, 404, 405, 410, 501):
                continue
            return False if method == "GET" and exc.code in (404, 410) else None
        except (OSError, ValueError):
            return None


def _read_text(path):
    # utf-8-sig drops a byte order mark, which would otherwise count as a character
    try:
        with open(path, encoding="utf-8-sig", errors="ignore") as fh:
            return unicodedata.normalize("NFC", fh.read()).strip()
    except Exception:
        return None


def _read_json(path):
    try:
        with open(path, encoding="utf-8-sig", errors="ignore") as fh:
            return json.load(fh)
    except Exception:
        return None


def field_key(key):
    """A JSON key as a listing field name: promotionalText and privacyPolicyUrl read as promotional_text and
    privacy_policy_url, the form asc metadata pull writes."""
    return re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", str(key)).lower()


def is_listing_json(name, data):
    """A JSON file counts as a listing only when most of its keys are listing fields and their values are text,
    so package.json, app.json and other project files are never read as a listing."""
    if name.lower() in NOT_LISTING_JSON or not isinstance(data, dict):
        return False
    known = [k for k in data if field_key(k) in ALIASES]
    return bool(known) and len(known) >= len(data) - len(known) and all(isinstance(data[k], str) for k in known)


def _listing_paths(d):
    """Listing-shaped files under d: .txt files named after a field and .json files, skipping dependency, build
    and hidden folders."""
    for top, dirs, files in os.walk(d):
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x.lower() not in SKIP_DIRS)
        for name in sorted(files):
            base, ext = os.path.splitext(name)
            if (ext == ".txt" and base.lower() in ALIASES) or ext == ".json":
                yield os.path.join(top, name)


def _claims_text(path):
    """The text of a --claims-from file: a plain text file as it is, or, for a screenshot_captions.json (the caption copy
    screenshot-compose draws), every headline and subtitle, one per line. None when the file cannot be read."""
    if path.lower().endswith(".json"):
        data = _read_json(path)
        captions = data.get("captions") if isinstance(data, dict) else None
        if isinstance(captions, dict):
            return "\n".join(str(entry.get(key, "")) for entry in captions.values() if isinstance(entry, dict)
                             for key in ("headline", "subtitle") if entry.get(key))
    return _read_text(path)


def _read_group_files(d):
    """Return {folder relative to d: [(path, base or None, text or dict)]} for listing files."""
    groups = {}
    paths = list(_listing_paths(d))
    for path in paths:
        if not path.endswith(".txt"):
            continue
        txt = _read_text(path)
        if txt is None:
            continue
        rel = os.path.relpath(os.path.dirname(path), d)
        groups.setdefault(rel, []).append(
            (path, os.path.splitext(os.path.basename(path))[0].lower(), txt)
        )
    for path in paths:
        if not path.endswith(".json"):
            continue
        data = _read_json(path)
        if is_listing_json(os.path.basename(path), data):
            groups.setdefault(os.path.relpath(os.path.dirname(path), d), []).append(
                (path, None, data)
            )
    return groups


def group_platform(rel, root=None):
    # The root's own name and its parent count too, so metadata/android and metadata/android/en-US stay Google.
    parts = rel.split(os.sep)
    if root:
        parts = os.path.abspath(root).split(os.sep)[-2:] + parts
    return "google" if "android" in [p.lower() for p in parts] else "apple"


def _fields_from(entries, aliases, conflicts=None):
    """Two files for one field keep the longest value, as origin/main did, and the clash goes to conflicts."""
    fields, src = {}, {}
    for path, base, val in entries:
        pairs = (
            [(aliases.get(base), val)]
            if base is not None
            else [
                (aliases.get(field_key(k)), unicodedata.normalize("NFC", v).strip() if isinstance(v, str) else "")
                for k, v in val.items()
            ]
        )
        for canon, v in pairs:
            # Keep recognized empty fields so an empty locale is not silently skipped
            # or replaced by a parent's shared URLs during a directory audit.
            if not canon:
                continue
            name = os.path.basename(path)
            if canon in fields and fields[canon] != v:
                keep_old = len(v) <= len(fields[canon])
                if conflicts is not None:
                    conflicts.append((canon, src[canon], name, v if keep_old else fields[canon]))
                if keep_old:
                    continue
            fields[canon], src[canon] = v, name
    return fields


def _is_below(child, parent):
    return child != parent and (parent == "." or child.startswith(parent + os.sep))


NON_LOCALE_DIRS = {"review_information", "trade_representative_contact_information"}


def load_locales(d, platform=None):
    """One audit unit per locale folder, each audited on its own.
    Files in a parent folder fill gaps in every locale below it.
    Returns a list of (label, platform, fields, conflicts)."""
    groups = _read_group_files(d)
    rels = sorted(groups)
    units = []
    unit_rels = []
    app_level = {}
    for rel in rels:
        # fastlane keeps app review and trade contact details in these folders, they are not store listings
        if os.path.basename(rel) in NON_LOCALE_DIRS:
            app_level.setdefault(os.path.dirname(rel), {}).update(_fields_from(groups[rel], ALIASES))
            continue
        plat = platform or group_platform(rel, d)
        aliases = GOOGLE_ALIASES if plat == "google" else ALIASES
        # fastlane's default folder only fills the real locales beside it, it is not a listing of its own
        if os.path.basename(rel) == "default" and any(
            o != rel and os.path.dirname(o) == os.path.dirname(rel)
            and os.path.basename(o) not in NON_LOCALE_DIRS and _fields_from(groups[o], aliases)
            for o in rels
        ):
            continue
        clash = []
        own = _fields_from(groups[rel], aliases, clash)
        if not own:
            continue
        # a folder that holds only shared values (urls, email) is not a locale when locales sit below it
        has_children = any(
            _is_below(o, rel) and _fields_from(groups[o], aliases) for o in rels
        )
        if has_children and not (set(own) - set(URL_FIELDS) - {"contact_email"}):
            continue
        merged, inherited = {}, []
        for a in sorted((o for o in rels if _is_below(rel, o)), key=len):
            near = []
            got = _fields_from(groups[a], aliases, near)
            inherited = [c for c in inherited if c[0] not in got] + near
            merged.update(got)
        # fastlane fills a locale from its default folder, which wins over a file further up, and both values are audited
        sib = os.path.join(os.path.dirname(rel), "default") if rel != "." else None
        if sib and sib.startswith("." + os.sep):
            sib = sib[2:]
        if sib and sib != rel and sib in groups and os.path.basename(rel) != "default":
            near = []
            got = _fields_from(groups[sib], aliases, near)
            up = [(k, "default", "parent folder", merged[k]) for k, v in got.items() if k in merged and merged[k] != v]
            inherited = [c for c in inherited if c[0] not in got] + near + up
            merged.update(got)
        merged.update(own)
        clash += [c for c in inherited if c[0] not in own]
        label = rel if rel != "." else (os.path.basename(os.path.abspath(d)) or d)
        units.append((label, plat, merged, sorted(set(clash))))
        unit_rels.append(rel)
    # review notes belong to their own app, so each app's notes are audited once with that app's first listing
    for parent, fields in sorted(app_level.items()):
        home = next((i for i, r in enumerate(unit_rels) if parent in ("", ".") or r == parent or _is_below(r, parent)), None)
        if home is None:
            units.append((os.path.join(parent, "review_information") if parent else "review_information", platform or "apple", fields, []))
        else:
            label, plat, merged, clash = units[home]
            extra = [(k, "review_information", "locale", merged[k]) for k, v in fields.items() if k in merged and merged[k] != v]
            units[home] = (label, plat, {**merged, **fields}, sorted(set(list(clash) + extra)))
    return units


# Fields left out of the comparison between languages: the name is often kept in every language on purpose, and the
# others are addresses or notes for review, not text a shopper reads.
NOT_COMPARED = {"name", *NOT_LISTING_TEXT}
LOCALE_FOLDER = re.compile(r"([a-z]{2,3})((?:[-_][a-z0-9]+)*)", re.IGNORECASE)
LETTER = re.compile(r"[^\W\d_]")


def locale_language(label):
    """The language of a locale folder (en-US and en-GB are both en; zh-Hans and zh-Hant stay apart, as their
    scripts differ), or None when the folder is not named after a locale."""
    name = os.path.basename(label)
    match = LOCALE_FOLDER.fullmatch(name)
    if not match or name.lower() == "default":
        return None
    language = match[1].lower()
    return language + match[2].lower().replace("_", "-") if language == "zh" else language


def untranslated_findings(units):
    """{unit index: [findings]}: fields that hold the same text as a locale of another language of the same listing
    (the same platform and the same parent folder), named on the later locale."""
    out = {}
    first = {}
    for index, (label, plat, fields, _clash) in enumerate(units):
        language = locale_language(label)
        if language is None:
            continue
        group = (plat, os.path.dirname(label))
        for field, value in sorted(fields.items()):
            if field in NOT_COMPARED or not isinstance(value, str):
                continue
            text = " ".join(unicodedata.normalize("NFC", value).split())
            if not LETTER.search(text):
                continue
            key = (group, field, text)
            seen = first.setdefault(key, [])
            earlier = [other for other, other_language in seen if other_language != language]
            if earlier:
                add(out.setdefault(index, []), "low", "BOTH-LISTING-UNTRANSLATED", field,
                    f"{field} is the same text as in {', '.join(earlier)}, another language",
                    f"Translate {field} for {os.path.basename(label)}, or confirm it is meant to stay in that language. "
                    "Shoppers and search in this language see the other language's words")
            seen.append((os.path.basename(label), language))
    return out


def load_dir(d):
    """Backward compatible flat view, the union of every locale, the longest value wins as on origin/main."""
    fields = {}
    for _label, _plat, f, _clash in load_locales(d):
        for k, v in f.items():
            if len(v) > len(fields.get(k, "")):
                fields[k] = v
    return fields


def main():
    args = sys.argv[1:]
    check_urls = "--check-urls" in args
    propose = "--propose" in args
    release_check = "--release-check" in args
    require_review_notes = "--require-review-notes" in args
    args = [a for a in args if a not in ("--check-urls", "--propose", "--release-check", "--require-review-notes")]
    claim_files = []
    while "--claims-from" in args:
        i = args.index("--claims-from")
        if i + 1 < len(args):
            claim_files.append(args[i + 1])
        del args[i : i + 2]

    platform = None
    if "--platform" in args:
        i = args.index("--platform")
        platform = (args[i + 1] if i + 1 < len(args) else "").lower()
        del args[i : i + 2]
        if platform not in PLATFORMS:
            print(
                f"metadata-audit. unknown platform '{platform}'. Use apple or google.",
                file=sys.stderr,
            )
            return 1

    raw = []
    d = None
    i = 0
    while i < len(args):
        a = args[i]
        if a.startswith("--"):
            raw.append((a[2:], args[i + 1] if i + 1 < len(args) else ""))
            i += 2
        elif os.path.isdir(a) or d is None:
            d = a
            i += 1
        else:
            i += 1

    if d and not os.path.isdir(d):
        print(
            f"metadata-audit. {d} is not a directory. Nothing was audited.",
            file=sys.stderr,
        )
        return 1

    try:
        vocabulary()
    except VocabularyError as exc:
        print(f"metadata-audit. NOT CHECKED. The word list {exc}. The listing was not audited; restore "
              "data/listing-vocabulary.json from the playbook and run again.", file=sys.stderr)
        return 1

    def cli_fields(plat):
        aliases = GOOGLE_ALIASES if plat == "google" else ALIASES
        out = {}
        for k, v in raw:
            out[aliases.get(k, k)] = v
        return out

    units = []
    if d:
        for label, plat, f, clash in load_locales(d, platform):
            cli = cli_fields(plat)
            f.update(cli)
            units.append((label, plat, f, [c for c in clash if c[0] not in cli]))
    if not units and raw:
        plat = platform or "apple"
        units.append(("command line", plat, cli_fields(plat), []))

    if not units and d:
        print(f"metadata-audit. no listing files found in {d}. Nothing was audited.")
        print(
            "Add name.txt, subtitle.txt, keywords.txt and description.txt (the fastlane metadata layout),"
        )
        print(
            "or pull them with scripts/pull-metadata.sh, or pass --name, --keywords and --description."
        )
        return 1
    if not units:
        print(
            "metadata-audit. nothing to audit. Pass a metadata directory, or --name, --keywords and --description."
        )
        return 0

    findings = []
    print("== Metadata Audit ==")
    if d:
        print("Scope. Full directory audit, including required listing fields for every locale.")
    else:
        print("Scope. Partial field audit. Full listing completeness and submission readiness were not assessed.")
    untranslated = untranslated_findings(units) if d else {}
    for position, (label, plat, fields, clash) in enumerate(units):
        print(
            f"Locale {label} ({plat}). Fields audited. {', '.join(sorted(fields.keys()))}"
        )
        # Review notes belong to the app, so a required-but-absent finding is reported once, not per locale.
        needs_notes = require_review_notes and position == 0
        unit = audit_fields(fields, check_urls=check_urls, platform=plat, require_listing=bool(d),
                            require_review_notes=needs_notes)
        seen = {(f["severity"], f["rule"], f["field"], f["message"]) for f in unit}
        options = {}
        for canon, a, b, alt in clash:
            options.setdefault(canon, [fields.get(canon)])
            if alt not in options[canon]:
                options[canon].append(alt)
        names = sorted(options)
        total = 1
        for n in names:
            total *= len(options[n])

        def audit_variant(values):
            for f in audit_fields({**fields, **values}, check_urls=check_urls, platform=plat,
                                  require_listing=bool(d), require_review_notes=needs_notes):
                key = (f["severity"], f["rule"], f["field"], f["message"])
                if key not in seen:
                    seen.add(key)
                    unit.append(f)

        # A capped Cartesian prefix can omit every alternate of an earlier field.
        # Ensure each value gets a pass, then retain the bounded cross-field audit.
        if total > 4096:
            for name in names:
                for alternate in options[name][1:]:
                    audit_variant({name: alternate})
        for combo in itertools.islice(itertools.product(*(options[n] for n in names)), 1, 4096):
            audit_variant(dict(zip(names, combo)))
        for canon, a, b, alt in clash:
            add(
                unit,
                "medium",
                "BOTH-METADATA-DECORATION",
                canon,
                f"{canon} has conflicting values in {a} and {b}, both were audited"
                + ("" if total <= 4096 else f" (each value and the first 4096 of {total} combinations)"),
                f"Keep one file for {canon} so the store gets the value you audited",
            )
        if position == 0:
            for path in claim_files:
                text = _claims_text(path)
                if text is None:
                    add(unit, "low", "BOTH-LISTING-COUNT-CLAIM", "claims-from",
                        f"{os.path.basename(path)} could not be read, so its counts were not listed",
                        "Pass a readable text file holding the screenshot copy")
                    continue
                claims = numeric_claims(text)
                if claims:
                    add_claim_finding(unit, os.path.basename(path), claims, os.path.basename(path))
        unit.extend(untranslated.get(position, []))
        if d:
            unit.extend(strength_findings(fields, plat == "apple"))
        for f in unit:
            f["locale"] = label
            findings.append(f)
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    findings.sort(key=lambda f: order.get(f["severity"], 9))

    crit = sum(1 for f in findings if f["severity"] == "critical")
    high = sum(1 for f in findings if f["severity"] == "high")
    med = sum(1 for f in findings if f["severity"] == "medium")
    low = sum(1 for f in findings if f["severity"] == "low")

    print("")
    if not findings:
        if d:
            print("Clean. No static metadata rejection risks found. Manual verification remains required.")
        else:
            print("No rejection risks found in the supplied fields. This is a partial audit.")
    for f in findings:
        print(f"  [{f['severity'].upper()}] {f['rule']}  ({f['field']}, {f['locale']})")
        print("      " + f["message"].replace("\n", "\n      "))
        print("      fix. " + f["fix"].replace("\n", "\n      "))
    print("")
    print(f"Summary. critical={crit} high={high} medium={med} low={low}")

    if propose and d:
        report = os.path.join(d, ".metadata-fixes.md")
        lines = [
            "# Metadata fix suggestions",
            "",
            "Proposed fixes from metadata-audit. Review each before applying. Source copy is not overwritten.",
            "",
        ]
        for f in findings:
            lines.append(
                f"- [{f['severity']}] {f['locale']} {f['field']}. {f['message']}"
            )
            lines.append(f"  - fix. {f['fix']}")
        with open(report, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        print(f"Wrote suggestions to {report}")

    if crit or high:
        return 2
    if release_check and any(f.get("unverified") for f in findings):
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
