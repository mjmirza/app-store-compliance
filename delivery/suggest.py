"""Draft declaration answers from the app source. Read-only: nothing is saved as an answer.

A hit is evidence that an answer may be needed. Finding nothing proves nothing, so no "no" answer is ever suggested."""
import os
from pathlib import Path
import re

# Folders that are not the app itself: tools, build output, dependencies, examples and tests. The same set is used by
# repo_hints, compared without case, so a sample app's dependency never becomes a suggestion for the app.
SKIP = {".git", ".claude", ".dart_tool", ".toolchains", ".fvm", ".gradle", ".build", ".symlinks", "build", "node_modules", "pods",
        "deriveddata", "vendor", "third_party", "example", "examples", "test", "tests", "androidtest", "ephemeral"}


def skipped(name):
    return name.lower() in SKIP or name.endswith(("Tests", "UITests"))
NAMES = {"AndroidManifest.xml", "Info.plist", "pubspec.yaml", "package.json", "build.gradle", "build.gradle.kts",
         "libs.versions.toml", "Podfile", "Package.swift"}
LIMIT = 1024 * 1024

# (pattern, {question: code})
RULES = (
    (r"google_mobile_ads|play-services-ads|react-native-google-mobile-ads|Google-Mobile-Ads|applovin",
     {"ads": "yes", "data_types": "identifiers", "data": "transmitted"}),
    (r"firebase[-_]analytics|@react-native-firebase/analytics|FirebaseAnalytics|amplitude|mixpanel",
     {"data": "transmitted", "data_types": "usage"}),
    (r"crashlytics|sentry", {"data": "transmitted", "data_types": "diagnostics"}),
    (r"firebase[-_]auth|FirebaseAuth|supabase|google_sign_in|sign_in_with_apple",
     {"account_creation": "yes", "data": "transmitted", "data_types": "contact_info"}),
    (r"in_app_purchase|purchases_flutter|react-native-iap|react-native-purchases|com\.android\.billingclient",
     {"purchases": "yes"}),
    (r"openai|anthropic|google_generative_ai|generativeai|firebase_ai|firebase_vertexai", {"ai": "yes"}),
    (r"android\.permission\.ACCESS_(FINE|COARSE)_LOCATION|NSLocation\w*UsageDescription", {"data_types": "location"}),
    (r"android\.permission\.ACCESS_BACKGROUND_LOCATION|NSLocationAlways", {"regulated": "background_location"}),
    (r"android\.permission\.BIND_VPN_SERVICE|android\.net\.VpnService", {"regulated": "vpn"}),
    (r"android\.permission\.FOREGROUND_SERVICE", {"regulated": "foreground_service"}),
    (r"android\.permission\.READ_CONTACTS|NSContactsUsageDescription", {"data_types": "contacts"}),
    (r"android\.permission\.READ_CALENDAR|NSCalendars\w*UsageDescription", {"data_types": "calendar"}),
    (r"NSHealthShareUsageDescription|android\.permission\.health\.", {"data_types": "health", "regulated": "health"}),
    (r"NSUserTrackingUsageDescription|com\.google\.android\.gms\.permission\.AD_ID", {"tracking": "yes"}),
)


def sources(repo):
    for folder, folders, files in os.walk(repo):
        folders[:] = [name for name in folders if not skipped(name)]
        for name in files:
            path = Path(folder) / name
            if name in NAMES and not path.is_symlink():
                yield path


def suggestions(repo):
    """One row per question: the suggested codes and the files and matched words behind them."""
    repo = Path(repo)
    if not repo.is_dir():
        return []
    found = {}
    for path in sources(repo):
        try:
            if path.stat().st_size > LIMIT:
                continue
            text = re.sub(r"<!--.*?-->", "", path.read_text(encoding="utf-8", errors="ignore"), flags=re.S)
        except OSError:
            continue
        for pattern, answers in RULES:
            match = re.search(pattern, text)
            if not match:
                continue
            for key, code in answers.items():
                row = found.setdefault(key, {"codes": [], "evidence": []})
                if code not in row["codes"]:
                    row["codes"].append(code)
                evidence = f"{path.relative_to(repo).as_posix()}: {match.group(0)}"
                if evidence not in row["evidence"]:
                    row["evidence"].append(evidence)
    return [{"key": key, "value": ",".join(row["codes"]), "evidence": row["evidence"]} for key, row in found.items()]
