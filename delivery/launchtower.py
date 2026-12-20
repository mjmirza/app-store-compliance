#!/usr/bin/env python3
"""Shared local Launch Tower workflow for the CLI and the macOS app."""
import argparse
import hashlib
import importlib
import json
import os
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import time
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

import appleauth
import envnames
from assets import EMPTY_PACK, PLAY_COUNTS, SLOTS, inspect_images
from approval import approved_sections, changes_since, comparable_sections, packet_sections, section
from buildlog import BuildLog, secret_values
from builds import (BuildStopped, aab_certificates, build_commands, build_host, declaration_source, digest, file_identity, git_source, lock, wait_for_host,
                    manifest_digest, run, tree_digest)
from intake import (CODE_LISTS, code_list, play_console_script, APP_DECLARATIONS, BASE, DECLARATIONS, REUSABLE, WORLDWIDE, apple_declarations, checklist,
                    declaration_questions, identity as intake_identity, open_questions, prefill, registration_matches, save_answers,
                    unresolved as unanswered)
from preflight import (TOOL_NEXT, auth_checks, build_inputs, build_outputs, build_readiness, build_tool_problems,
                       capacity_checks, device_choices, device_inventory, local_checks, probe_store, signing_inputs,
                       tool_checks)
import privacy_text
import standing
import storestate
import workspace_location
from journey import ASKED, DECIDED
from readback import device_readback, store_readback
from requirements import CONDITIONS as STORE_CONDITIONS, APP_CONDITIONS, console_source, production_access_blocked
from requirements import validate as validate_requirements
from screenshot_sizes import PLATFORM_KINDS as APPLE_SCREENSHOT_PLATFORMS, report as size_report, required_gaps
from testing import TEST_STAGES, latest_qa_issues, save_observation, test_progress, validate_invite
from workflow import (NON_GATING, PUBLISHED, REVIEW_APPROVED, REVIEW_REJECTED, REVIEW_WAIT, SUBMISSION_READY,
                      apple_build_step, decorate_steps, environment_steps, rejection_step, test_steps, workflows)


class _LazyModule:
    """A module imported on first use. Most commands need only a few of the modules, and importing all of them made
    every call wait. Reading, setting or deleting an attribute acts on the real module, as with a plain import."""
    __slots__ = ("_name", "_mod")

    def __init__(self, name):
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_mod", None)

    def _load(self):
        mod = object.__getattribute__(self, "_mod")
        if mod is None:
            mod = importlib.import_module(object.__getattribute__(self, "_name"))
            object.__setattr__(self, "_mod", mod)
        return mod

    def __getattr__(self, attr):
        return getattr(self._load(), attr)

    def __setattr__(self, attr, value):
        setattr(self._load(), attr, value)

    def __delattr__(self, attr):
        delattr(self._load(), attr)

    def __dir__(self):
        return dir(self._load())

    def __repr__(self):
        return f"<lazy module {object.__getattribute__(self, '_name')!r}>"


glob = _LazyModule("glob")
plistlib = _LazyModule("plistlib")
traceback = _LazyModule("traceback")
app_preview = _LazyModule("app_preview")
workspace_migration = _LazyModule("workspace_migration")
apple_results = _LazyModule("apple_results")
creative_assets = _LazyModule("creative_assets")
android_capture = _LazyModule("android_capture")
device_capture = _LazyModule("device_capture")
device_import = _LazyModule("device_import")
composer = _LazyModule("compose")
feature_composer = _LazyModule("compose_feature")
osg_texts = _LazyModule("osg_texts")
policy_pages = _LazyModule("policy_pages")
store_lookup = _LazyModule("store_lookup")
fixplan = _LazyModule("fixplan")
pages = _LazyModule("pages")
catalog = _LazyModule("products")
guide = _LazyModule("start")
autopilot = _LazyModule("autopilot")
existing_listing = _LazyModule("existing_listing")
apple_signing = _LazyModule("apple_signing")
build_settings = _LazyModule("build_settings")
dependencies = _LazyModule("dependencies")
contacts = _LazyModule("contacts")
source_version = _LazyModule("source_version")
locale_check = _LazyModule("locale_check")
health_terms = _LazyModule("health_terms")
play_account = _LazyModule("play_account")
listing_copy = _LazyModule("listing_copy")
distribution = _LazyModule("regions")
testers = _LazyModule("testers")
locale_edit = _LazyModule("locale_edit")
uploads = _LazyModule("uploads")
updating = _LazyModule("update")


def bundle_problem(*args, **kwargs):
    from idrules import bundle_problem as _fn
    return _fn(*args, **kwargs)


def resolve_jdk(*args, **kwargs):
    from jdk import resolve_jdk as _fn
    return _fn(*args, **kwargs)


def lead_times(*args, **kwargs):
    from leadtimes import lead_times as _fn
    return _fn(*args, **kwargs)


def suggestions(*args, **kwargs):
    from suggest import suggestions as _fn
    return _fn(*args, **kwargs)

ROOT = Path(__file__).resolve().parents[1]
STORES = {"ios": ("App Store Connect", "https://appstoreconnect.apple.com/apps"),
          "macos": ("App Store Connect", "https://appstoreconnect.apple.com/apps"),
          "android": ("Play Console", "https://play.google.com/console")}
MANUAL = {
    "account": "アプリ登録、契約、アカウント権限と対象ストアIDの照合",
    "device": "対象成果物での主要操作・端末・アクセシビリティ確認",
    "declarations": "プライバシー・年齢・暗号化等の担当者による申告確定",
    "checklist": "提出前チェックリストの適用項目と指摘への対応",
    "storefront": "保存済みのビルド、掲載内容、価格、地域、公開方法の照合",
}
# Launch Tower自身の検査ルール。変わると自動の監査（source）はやり直す。人の確認は消さず、記録の後に変わったことを
# 「見直しのおすすめ」として示すだけにする（rules_update）。
GUARD_RULES = {
    "agent-os/hooks/launchtower-guard.sh": "ソース監査のガード", "scripts/fleet-sweep.py": "監査結果の読み取り",
    "scripts/macos-source-audit.py": "macOSのソース監査", "scripts/android-target-sdk.py": "Androidの対象SDKの判定",
    "scripts/validate-privacy-manifest.py": "Privacy Manifestの検査", "scripts/deadline-checker.py": "規制の期限の判定",
    "data/regulatory-deadlines.json": "規制の期限データ", "scripts/guard-context.py": "ガードの前後関係の読み取り",
    "data/guard-purpose-strings.json": "ガードが見るパッケージの目的文字列の表",
}
LISTING_RULES = {"scripts/metadata-audit.py": "掲載原稿の監査", "data/listing-vocabulary.json": "掲載原稿の監査の語彙"}
# 入力の組み立てを変えた人の確認。変える前の入力で記録し、その入力が今も同じなら、新しい入力へ引き継ぐ（carry_forward）。
CARRIED = ("declaration_plan", "declarations", "checklist")
IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}\Z")
REGISTRATION_CHANGED = "ストア登録先が変わりました。対象版の配信設定を再登録してください。"


def now():
    return datetime.now(timezone.utc).isoformat()


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def fingerprint(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


# Who hears which part of a long command has started. Set only while the worker runs a request that asked for it
# (serve_worker); a one-shot run has nobody listening.
LISTENER = None
# The parts `announce` names. The Mac app has a short working word for each (`SimpleStatus.stageTitle`); a name it does not
# know keeps the word of the whole command, so a new one works before it has words.
STAGES = ("store", "device", "build_wait", "build", "source", "build_preflight", "metadata", "qa", "registered_qa",
          "local_draft", "publication", "upload_build", "apple_draft", "review_draft", "play_edit", "approval")


def announce(stage, release=None):
    """Say which part of a long command starts now (the check, task or step name). It is for the screen only: it changes
    nothing the command does or returns, and a listener that is gone is not an error of the command."""
    if LISTENER is not None:
        try:
            LISTENER(stage, release["id"] if release else None)
        except (OSError, ValueError):
            pass


def workspace():
    return workspace_location.resolve(envnames.get("LAUNCHTOWER_WORKSPACE_DIR"))


def token(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError("識別子・版・ビルド番号の形式を確認してください。")
    return value


def absolute(base, value):
    return str((Path(base) / value).resolve()) if value else None


def fields_only(value, keys):
    if not isinstance(value, dict) or value.keys() - set(keys.split()):
        raise ValueError("設定に認識できない項目があります。サンプルの項目名を確認してください。")


def manifest_path(value):
    if not isinstance(value, str):
        return False
    path = Path(value)
    return (not path.is_absolute() and ".." not in path.parts and value == path.as_posix()
            and path.name == "PrivacyInfo.xcprivacy")


def read_json(path):
    """利用者が指定したJSONを読む。失敗はファイルと行が分かる文にする。"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"ファイルが見つかりません。{path}") from None
    except UnicodeDecodeError:
        raise ValueError(f"UTF-8で保存してください。{path}") from None
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSONの書式を確認してください。{path} の{exc.lineno}行目") from None


def valid_declaration(item, value):
    if item["key"] in CODE_LISTS:
        try:
            return isinstance(value, str) and code_list(item["key"], value) == value
        except ValueError:
            return False
    return value in {option["value"] for option in item["options"]} - {"pending"}


def profile_from(source):
    profile = read_json(source)
    fields_only(profile, "id name repo targets")
    token(profile["id"])
    if not isinstance(profile["name"], str) or not profile["name"].strip():
        raise ValueError("アプリ名を入力してください。")
    profile["repo"] = absolute(source.parent, profile["repo"])
    if not profile["repo"] or not Path(profile["repo"]).is_dir():
        raise ValueError("リポジトリの場所を確認してください。")
    if not profile["targets"] or profile["targets"].keys() - STORES.keys():
        raise ValueError("ストアの対象を登録してください。")
    for platform, target in profile["targets"].items():
        fields_only(target, "bundle store_id provider auth_env team_id signer_sha256 build_method build_command preflight qa_command capture_command project workspace scheme archive export_options export_path gradle_task bundletool java_home required_entries slots locales placement_groups play_staging issuer_id transporter_key_id privacy_manifest_sources qa_required play_console_developer_id play_console_app_id default_language app_type price_type public_pages public_pages_status public_pages_connect tester_plan tester_count tester_emails contact_public contact_private contact_ready listing_copy listing_languages listing_tone distribution distribution_countries declarations sku categories copyright_holder base_territory products play_account")
        problem = bundle_problem(target["bundle"], [platform])
        if problem:
            raise ValueError(problem)
        if target["build_method"] not in {"flutter", "xcode", "gradle", "ci"}:
            raise ValueError("ビルド方式を確認してください。")
        for name in ("store_id", "provider", "auth_env", "team_id", "issuer_id", "transporter_key_id", "sku"):
            if target.get(name):
                token(target[name])
        for name, allowed in (("default_language", {"ja", "en-US", "other"}), ("app_type", {"app", "game"}),
                              ("price_type", {"free", "paid"})):
            if name in target and (target[name] not in allowed or name == "app_type" and platform != "android"):
                raise ValueError(f"{name} の値を確認してください。")
        if "play_account" in target and (target["play_account"] not in play_account.KIND_KEYS or platform != "android"):
            raise ValueError("play_account には personal・organization・none のどれかを、Androidの対象に指定してください。")
        if "base_territory" in target and not re.fullmatch(r"[A-Z]{3}", str(target["base_territory"])):
            raise ValueError("base_territory には JPN のような3文字の地域IDを指定してください。")
        if "products" in target:
            catalog.check(target["products"], [platform])
        if "declarations" in target:
            asked = declaration_questions()
            declared = target["declarations"]
            if (not isinstance(declared, dict) or declared.keys() - set(APP_DECLARATIONS)
                    or platform == "android" and "encryption" in declared
                    or any(not valid_declaration(asked[key], value) for key, value in declared.items())):
                raise ValueError("declarations の値を確認してください。")
        for name, allowed in (("public_pages", pages.PLACE_KEYS), ("public_pages_status", pages.STATUS_KEYS),
                              ("public_pages_connect", pages.CONNECT_KEYS)):
            if name in target and target[name] not in allowed:
                raise ValueError(f"{name} の値を確認してください。")
        for name, allowed in (("contact_public", contacts.POLICY_KEYS), ("contact_private", contacts.PRIVATE_KEYS),
                              ("contact_ready", contacts.READY_KEYS)):
            if name in target and target[name] not in allowed:
                raise ValueError(f"{name} の値を確認してください（メールアドレスは登録できません）。")
        for name, allowed in (("listing_copy", listing_copy.CHOICE_KEYS), ("listing_languages", listing_copy.LANGUAGE_KEYS),
                              ("listing_tone", listing_copy.TONE_KEYS)):
            if name in target and target[name] not in allowed:
                raise ValueError(f"{name} の値を確認してください。")
        if "distribution" in target and target["distribution"] not in distribution.CHOICE_KEYS:
            raise ValueError("distribution の値を確認してください。")
        countries = target.get("distribution_countries", [])
        if not isinstance(countries, list) or any(not isinstance(c, str) or not re.fullmatch(r"[A-Z]{2}", c) for c in countries):
            raise ValueError("distribution_countries には二文字の地域コードの配列を指定してください。")
        for name, allowed in (("tester_plan", {"self", "others", "pending"}), ("tester_emails", {"ready", "later", "pending"})):
            if name in target and target[name] not in allowed:
                raise ValueError(f"{name} の値を確認してください。")
        if "tester_count" in target and (not isinstance(target["tester_count"], str) or not re.fullmatch(r"[0-9]{1,3}|pending", target["tester_count"])):
            raise ValueError("tester_count は人数の数字で指定してください（メールアドレスは登録できません）。")
        console_ids = ("play_console_developer_id", "play_console_app_id")
        if any(key in target for key in console_ids) and (platform != "android" or any(
                not isinstance(target.get(key), str) or not re.fullmatch(r"[0-9]{1,24}", target[key]) for key in console_ids)):
            raise ValueError("Play Consoleの開発者IDとアプリIDを数字の文字列で両方登録してください。")
        for name in ("build_command", "preflight", "qa_command", "capture_command"):
            if name in target:
                argv = target[name]
                if not isinstance(argv, list) or not argv or any(not isinstance(arg, str) or not arg for arg in argv):
                    raise ValueError("実行するコマンドを引数の配列で指定してください。")
        categories = target.get("categories", [])
        if (not isinstance(categories, list) or len(categories) > 2 or len(set(categories)) != len(categories)
                or any(not isinstance(item, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", item) for item in categories)):
            raise ValueError("カテゴリは PRODUCTIVITY のようなIDを、主・副の順に2つまで指定してください。")
        holder = target.get("copyright_holder", "")
        if not isinstance(holder, str) or len(holder) > 100 or any(not c.isprintable() for c in holder):
            raise ValueError("著作権表示の権利者名は100文字以内で指定してください。")
        locales = target.get("locales", ["ja"])
        if not isinstance(locales, list) or not locales or len(set(locales)) != len(locales):
            raise ValueError("掲載言語を確認してください。")
        for locale in locales:
            token(locale)
        target["locales"] = locales
        slots = target.get("slots", {})
        limits = PLAY_COUNTS if platform == "android" else {slot: (1, 10) for slot in SLOTS[platform].values()}
        if (slots.keys() - limits.keys()
                or any(type(count) is not int or not limits[slot][0] <= count <= limits[slot][1]
                       for slot, count in slots.items())):
            raise ValueError("端末枠と画像の枚数を確認してください。")
        if "java_home" in target and (platform != "android" or not isinstance(target["java_home"], str)
                                     or not target["java_home"].strip()):
            raise ValueError("Androidのjava_homeにはJDKのホームフォルダを指定してください。")
        if "signer_sha256" in target and not isinstance(target["signer_sha256"], str):
            raise ValueError("アップロード証明書のSHA-256は文字列で指定してください。")
        for name in ("project", "workspace", "archive", "export_options", "export_path", "bundletool", "java_home"):
            if target.get(name):
                target[name] = absolute(profile["repo"], str(Path(target[name]).expanduser()) if name == "java_home" else target[name])
        for group in target.get("placement_groups", {}).values():
            token(group)
        if "play_staging" in target and type(target["play_staging"]) is not bool:
            raise ValueError("play_staging には true または false を指定してください。")
        if "qa_required" in target and type(target["qa_required"]) is not bool:
            raise ValueError("qa_required には true または false を指定してください。")
        mapping = target.get("privacy_manifest_sources", {})
        if not isinstance(mapping, dict) or (
            mapping and (platform != "ios" or any(not manifest_path(path) for path in (*mapping.keys(), *mapping.values()))
                         or len(set(mapping.values())) != len(mapping))
        ):
            raise ValueError("iOSのソースと同梱Privacy Manifestの相対パスを確認してください。")
        target["platform"] = platform
    return profile


def release_from(source, profile, value):
    fields_only(value, "app platform version build track pack artifact artifact_pattern metadata regions region_scope region_excludes price purchases publication first test_plan update play_track")
    if value["app"] != profile["id"]:
        raise ValueError("配信設定のアプリが一致しません。")
    target = profile["targets"][value["platform"]]
    version, build = token(value["version"]), token(value["build"])
    track = token(value.get("track", "production"))
    if target["platform"] != "android" and track != "production":
        raise ValueError("Appleのストア配信案件はproductionを指定してください。")
    if "play_track" in value and (track != "closed" or not isinstance(value["play_track"], str)
                                  or not re.fullmatch(r"[^\s/?#%]{1,50}", value["play_track"])):
        raise ValueError("play_track には、クローズドテストの版で、Play APIでのトラック名を指定してください。")
    for name in ("first", "purchases"):
        if name in value and type(value[name]) is not bool:
            raise ValueError("初回・支援購入には true または false を指定してください。")
    if value.get("publication") not in (None, "manual", "automatic"):
        raise ValueError("公開方式を確認してください。")
    if "test_plan" in value:
        plan = value["test_plan"]
        if (not isinstance(plan, dict) or not plan or
                (value["platform"] != "ios" and (value["platform"] != "android" or track == "production")) or
                any(not isinstance(device, str) or not device.strip() or device != device.strip() or
                    not isinstance(operations, list) or not operations or
                    any(not isinstance(operation, str) or not operation.strip() or operation != operation.strip()
                        for operation in operations) or len(set(operations)) != len(operations)
                    for device, operations in plan.items())):
            raise ValueError("test_plan には端末名と重複のない操作名の配列を指定してください。")
    if "update" in value:
        if value.get("first") is True or track != "production":
            raise ValueError("update は公開中アプリの本番案件（first は false）に指定してください。")
        value.update(update=updating.settings(value["update"]), first=False)
    regions = value.get("regions", [])
    if not isinstance(regions, list) or any(not isinstance(region, str) or not re.fullmatch(r"[A-Z]{2}", region)
                                            for region in regions):
        raise ValueError("配信地域には二文字の地域コードを指定してください。")
    region_scope = value.pop("region_scope", None)
    if region_scope is not None:
        if region_scope != WORLDWIDE or track == "internal":
            raise ValueError("全世界配信は、内部テスト以外の案件の region_scope に worldwide を指定してください。")
        value["region_scope"] = region_scope
    excluded = value.pop("region_excludes", None)
    if excluded is not None:
        if (region_scope is None or not isinstance(excluded, list)
                or any(not isinstance(c, str) or not re.fullmatch(r"[A-Z]{2}", c) for c in excluded)):
            raise ValueError("region_excludes は region_scope が worldwide の案件に、二文字の地域コードの配列で指定してください。")
        if excluded:
            value["region_excludes"] = sorted(set(excluded))
    value["regions"] = sorted(set(regions))
    for name in ("pack", "artifact", "artifact_pattern", "metadata"):
        value[name] = absolute(source.parent, value.get(name))
    value.update(version=version, build=build, track=track,
                 id="/".join((value["app"], value["platform"], version, build, track)))
    return value


_INITIALIZED_DBS = set()


def schema_key(db, path):
    """Which ledger file, and which version of its schema, this process already created the tables in.

    The file's identity tells a replaced ledger (a restore, another workspace) from the one seen before, and
    schema_version changes whenever a table is created or dropped, so a file overwritten in place with an older
    ledger, or one whose tables were dropped, is set up again instead of failing with "no such table"."""
    try:
        info = path.stat()
        identity = (str(path), info.st_dev, info.st_ino)
    except OSError:
        return None
    return (*identity, db.execute("PRAGMA schema_version").fetchone()[0])


@contextmanager
def database(folder):
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    path = folder / "delivery.sqlite3"
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        # synchronous is a setting of the connection, not of the file, so every connection sets it. With WAL,
        # NORMAL keeps the ledger consistent after a crash; only the last commits before a power loss can be lost.
        db.execute("PRAGMA synchronous = NORMAL")
        known = schema_key(db, path)
        if known is None or known not in _INITIALIZED_DBS:
            try:
                # Kept in the file. A file system without shared memory keeps the rollback journal instead.
                db.execute("PRAGMA journal_mode = WAL")
            except sqlite3.OperationalError:
                pass
            db.executescript("""
                CREATE TABLE IF NOT EXISTS profiles (id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS releases (id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS settings (id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS evidence (
                    release TEXT NOT NULL REFERENCES releases(id), name TEXT NOT NULL,
                    digest TEXT NOT NULL, state TEXT NOT NULL, data TEXT NOT NULL, time TEXT NOT NULL,
                    PRIMARY KEY(release, name, digest)
                );
                CREATE TABLE IF NOT EXISTS operations (
                    release TEXT NOT NULL REFERENCES releases(id), action TEXT NOT NULL,
                    digest TEXT NOT NULL, state TEXT NOT NULL, data TEXT NOT NULL, time TEXT NOT NULL,
                    PRIMARY KEY(release, action, digest)
                );
                CREATE TABLE IF NOT EXISTS legacy_mac (
                    id TEXT PRIMARY KEY, data TEXT NOT NULL, time TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS test_observations (
                    id INTEGER PRIMARY KEY, release TEXT NOT NULL REFERENCES releases(id),
                    scope TEXT NOT NULL, stage TEXT NOT NULL, device TEXT NOT NULL,
                    operation TEXT NOT NULL, data TEXT NOT NULL, time TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS test_observations_scope
                    ON test_observations(release, scope, stage, device, operation, id);
                CREATE TABLE IF NOT EXISTS readbacks (
                    id INTEGER PRIMARY KEY, release TEXT NOT NULL REFERENCES releases(id), scope TEXT NOT NULL,
                    kind TEXT NOT NULL, subject TEXT NOT NULL, data TEXT NOT NULL, time TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS store_conditions (
                    id INTEGER PRIMARY KEY, scope TEXT NOT NULL, field TEXT NOT NULL,
                    value TEXT NOT NULL, source TEXT NOT NULL, time TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS store_conditions_scope ON store_conditions(scope, field, id);
                CREATE TABLE IF NOT EXISTS store_states (
                    id INTEGER PRIMARY KEY, release TEXT NOT NULL, scope TEXT NOT NULL, item TEXT NOT NULL,
                    value TEXT NOT NULL, source TEXT NOT NULL, note TEXT NOT NULL, local TEXT NOT NULL, time TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS store_states_scope ON store_states(scope, item, id);
                CREATE INDEX IF NOT EXISTS readbacks_release_scope
                    ON readbacks(release, scope, kind, subject, id);
                CREATE TABLE IF NOT EXISTS artifact_checks (key TEXT PRIMARY KEY, data TEXT NOT NULL, time TEXT NOT NULL);
            """)
            known = schema_key(db, path)
            if known is not None:
                _INITIALIZED_DBS.add(known)
        yield db


def migrate(db, path):
    try:
        content = path.read_text()
    except FileNotFoundError:
        if path.with_suffix(".json.previous").is_file():
            raise ValueError("既存のMac案件は、Mac App Storeの画面でバックアップから復元してください。")
        return 0
    try:
        projects = json.loads(content)["projects"]
    except (ValueError, KeyError, TypeError):
        raise ValueError(f"既存Mac案件の形式を確認してください。{path}") from None
    if not isinstance(projects, list):
        raise ValueError("既存Mac案件の形式を確認してください。")
    before = db.total_changes
    with db:
        for project in projects:
            db.execute("INSERT OR IGNORE INTO legacy_mac VALUES (?, ?, ?)",
                       (token(project["id"]).lower(), encoded(project), now()))
    return db.total_changes - before


def fetch(db, table, key):
    row = db.execute(f"SELECT data FROM {table} WHERE id = ?", (key,)).fetchone()
    if not row:
        raise ValueError(f"登録を確認してください。{key}")
    return json.loads(row["data"])


def save_config(db, table, value):
    with db:
        db.execute(f"INSERT INTO {table} VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                   (value["id"], encoded(value)))


def saved_setting(db, identifier):
    row = db.execute("SELECT data FROM settings WHERE id=?", (identifier,)).fetchone()
    return json.loads(row["data"]) if row else None


def profile_repo(db, release_id):
    return fetch(db, "profiles", fetch(db, "releases", release_id)["app"])["repo"]


def release_defaults(db):
    row = db.execute("SELECT data FROM settings WHERE id = 'release_defaults'").fetchone()
    return json.loads(row["data"])["regions"] if row else None


def record(db, release, name, digest, state, data):
    # 以前の公開記録は、同じ条件の再照会で上書きされる前に読む。
    published = name == "publication" and published_record(db, release)
    with db:
        db.execute("INSERT OR REPLACE INTO evidence VALUES (?, ?, ?, ?, ?, ?)",
                   (release["id"], name, digest, state, encoded(data), now()))
        # 公開した事実は、同じ条件の再照会で上書きされない別の行に残す。手動の訂正だけが取り消す。
        if name == "publication" and (state == "pass" or data.get("source") == "manual"):
            db.execute("INSERT OR REPLACE INTO evidence VALUES (?, 'published_record', '', ?, ?, ?)",
                       (release["id"], state, encoded(data), now()))
        elif published:
            db.execute("INSERT OR IGNORE INTO evidence VALUES (?, 'published_record', '', 'pass', '{}', ?)",
                       (release["id"], now()))


def account_restriction(release, target):
    """The Play account kind against the saved `regulated` answer, for Android releases only."""
    if release["platform"] != "android":
        return None
    values = {item["key"]: item["value"] for item in checklist(release, target)["fields"]}
    regulated = values.get("regulated") or (target.get("declarations") or {}).get("regulated")
    return play_account.assess(target.get("play_account"), regulated)


def account_field(release, target):
    restriction = account_restriction(release, target)
    return {"play_account_restriction": restriction} if restriction and restriction["state"] != "ok" else {}


def finding(name, state, message, **extra):
    return {"name": name, "state": state, "message": message, **extra}


def observe(db, release, name, digest, missing):
    row = db.execute("SELECT * FROM evidence WHERE release=? AND name=? AND digest=?",
                     (release["id"], name, digest)).fetchone()
    if row:
        evidence = json.loads(row["data"])
        return finding(name, row["state"], evidence.pop("message"), **evidence)
    old = db.execute("SELECT 1 FROM evidence WHERE release=? AND name=? LIMIT 1", (release["id"], name)).fetchone()
    return finding(name, "stale" if old else "pending", missing)


def rule_digests():
    labels = {**GUARD_RULES, **LISTING_RULES}
    missing = [name for name in labels if not (ROOT / name).is_file()]
    if missing:
        # 欠けた規則では監査も記録の照合もできない。生の OSError ではなく、何が欠けて何をすればよいかを示す。
        names = "、".join(f"{labels[name]}（{name}）" for name in missing)
        raise ValueError(f"Launch Towerの検査ルールが見つかりません: {names}。インストールが不完全です。"
                         "アプリを入れ直すか、リポジトリから実行してください。")
    return {name: digest(ROOT / name) for name in labels}


def contexts(profile, target, release, source, images, artifact, *, declared=None, rules=None):
    """The inputs each piece of evidence is bound to. A change to any of them turns that evidence stale.

    Automatic audits (source, build_preflight, metadata, qa) are cheap to run again, so they follow the whole app tree
    and Launch Tower's own rules. What a person confirmed follows only what the confirmation is about: the declarations
    follow the files a declaration can depend on (`declared`, builds.declaration_source) and the artifact's packaged
    privacy manifests or target SDK, not README edits, code or untracked notes; the checklist follows those, the signed
    artifact, the listing and the release terms, not Launch Tower's rules. Without `declared` the whole tree is used."""
    return context_keys(profile, target, release, source, images, artifact, declared=declared, rules=rules)[0]


def context_keys(profile, target, release, source, images, artifact, *, declared=None, rules=None):
    """(keys, legacy): `legacy` holds, for the evidence in CARRIED, the key the inputs used before gave."""
    identity = [target["platform"], target["bundle"], release["version"], release["build"], release["track"]]
    def store_ids(named):
        ids = [identity, named.get("store_id"), named.get("provider"), named.get("auth_env")]
        if "play_console_app_id" in named:
            ids.extend([named["play_console_developer_id"], named["play_console_app_id"]])
        return ids
    store = store_ids(recorded_target(target))
    local_metadata = release.get("metadata")
    listing = tree_digest(Path(local_metadata)) if local_metadata and Path(local_metadata).is_dir() else None
    assets = [{key: value for key, value in image.items() if key != "path"} for image in images]
    terms = [release.get(key) for key in ("regions", "price", "purchases", "publication", "first")]
    if release.get("region_scope") == WORLDWIDE:
        terms.append(WORLDWIDE)
    if release.get("region_excludes"):
        terms.append(release["region_excludes"])
    artifact_digest = artifact.get("sha256")
    rules = rule_digests() if rules is None else rules
    guard_rules = [rules[name] for name in GUARD_RULES]
    listing_rules = [rules[name] for name in LISTING_RULES]
    declared = source if declared is None else declared
    # 申告に関わる成果物の中身。Appleは同梱のPrivacy Manifest、Androidは対象SDK（DTSDKNameはXcodeの版で変わるので使わない）。
    packaged = ({"sdk": artifact.get("sdk")} if target["platform"] == "android" else
                {"privacy_manifests": artifact.get("privacy_manifests")})
    source_rules = [identity, profile["repo"], source, guard_rules]
    if target["platform"] == "android":
        source_rules.extend([artifact_digest, artifact.get("sdk")])
    if target.get("privacy_manifest_sources"):
        source_rules.extend([target["privacy_manifest_sources"], artifact_digest])
    inputs = {
        "source": source_rules,
        "build_preflight": [identity, source, target.get("preflight")] +
                           ([target["java_home"]] if target.get("java_home") else []),
        "metadata": [identity, listing, target["locales"], listing_rules,
                     *(["review_notes"] if review_notes_required(target, release) else [])],
        "account": store_ids(target),  # This one confirms the IDs themselves, so a newly filled ID asks for it again.
        "declaration_plan": [store, declared, terms],
        "device": [identity, artifact_digest],
        "declarations": [store, declared, packaged, terms],
        "checklist": [store, declared, artifact_digest, assets, listing, terms],
        "storefront": [store, artifact_digest, assets, listing, terms],
        "qa": [identity, artifact_digest, target.get("qa_command")],
        "publication": [store, terms],
    }
    # 変える前の入力には、後から足したガードの補助は入っていなかった。
    recorded_rules = [rules[name] for name in GUARD_RULES if name != "scripts/guard-context.py"]
    legacy = {
        "declaration_plan": [store, source, terms],
        "declarations": [store, source, artifact_digest, terms],
        "checklist": [store, source, artifact_digest, assets, listing, terms, recorded_rules, listing_rules],
    }
    # 版に保存した回答と、`start` で答えて版にまだ保存していない申告の両方を、再確認の判定に入れる。
    answers = {item["key"]: item["value"] for item in checklist(release, target)["fields"]
               if item["key"] not in (*BASE, "test_plan") and (
                   item["state"] == "saved" and release.get("intake")
                   or item["state"] == "prefilled" and item["key"] in DECLARATIONS)
               } if release.get("intake") or target.get("declarations") else {}
    declarations = {key: answers[key] for key in DECLARATIONS if key in answers}
    for values in (inputs, legacy):
        if declarations:
            for name in ("declaration_plan", "declarations", "checklist"):
                values[name].append(declarations)
        if answers.get("supported_devices"):
            values["checklist"].append(answers["supported_devices"])
    if answers.get("supported_devices"):
        inputs["storefront"].append(answers["supported_devices"])
    return ({name: fingerprint(value) for name, value in inputs.items()},
            {name: fingerprint(value) for name, value in legacy.items()})


def carry_forward(db, release, name, digest, previous, **extra):
    """Keep a confirmation recorded under the inputs used before (`previous`) when those inputs are still the same now.
    The inputs used before covered the whole tree and Launch Tower's rules, so their being unchanged means the narrower
    inputs are unchanged too. A confirmation that is already stale under them cannot be carried: what changed since is
    not known. The row is copied once with its original time; `extra` is added to its data."""
    if previous == digest or db.execute("SELECT 1 FROM evidence WHERE release=? AND name=? AND digest=?",
                                        (release["id"], name, digest)).fetchone():
        return
    row = db.execute("SELECT state, data, time FROM evidence WHERE release=? AND name=? AND digest=?",
                     (release["id"], name, previous)).fetchone()
    if row:
        with db:
            db.execute("INSERT OR IGNORE INTO evidence VALUES (?, ?, ?, ?, ?, ?)",
                       (release["id"], name, digest, row["state"], encoded({**json.loads(row["data"]), **extra}), row["time"]))


def rules_update(check, rules):
    """A recorded checklist stays valid when Launch Tower's rules change. Say so, and which rules changed, so the person can
    look again where it matters. The digests saved with the record are not shown."""
    recorded = check.pop("rules", None)
    if not isinstance(recorded, dict) or check["state"] not in ("pass", "blocked"):
        return
    labels = {**GUARD_RULES, **LISTING_RULES}
    changed = [labels.get(name, name) for name, value in rules.items() if recorded.get(name) != value]
    if changed:
        check["rules_updated"] = {"rules": changed, "message": (
            f"記録の後に、Launch Towerの確認ルールが更新されました（{'、'.join(dict.fromkeys(changed))}）。"
            "記録は有効なままです。この版に関係する変更か、提出前チェックリストを見直してください。")}


def uploaded_record(db, target, release):
    """The ledger's own record that this release's build reached a store: a store reading of the same build, an upload
    request, or a recorded publication. It says nothing about whether a local copy of the build still exists."""
    readbacks = saved_readbacks(db, target, release, include_history=False)
    for kind in ("production_store", "test_store"):
        seen = readbacks.get(kind) or {}
        if seen.get("outcome") == "observed" and str(seen.get("build", seen.get("versionCode"))) == str(release["build"]):
            return {"source": kind, "observed_at": seen["observed_at"]}
    for row in history(db, release, "upload-build"):
        if row["state"] in {"requested", "received", "build_verified", "verified"}:
            return {"source": "upload-build", "observed_at": row["time"]}
    if published_record(db, release):
        return {"source": "published_record", "observed_at": None}
    return None


# A list or status view verifies each signed artifact again only when something its verification reads has changed. The
# verification runs jarsigner, keytool and bundletool (or codesign) and takes about a second per artifact. Commands that
# gate a store step never read this record: they verify the artifact in full and refresh the record.
ARTIFACT_CHECK_HOURS = 24
ARTIFACT_VERIFIER_FILES = ("delivery/builds.py", "delivery/jdk.py", "scripts/validate-privacy-manifest.py")


def artifact_signature(path):
    """What changes whenever the bytes can have changed: device, inode, size, mode, modification and change time of the
    file, or of every entry of an archive folder. The change time cannot be set back by a program."""
    def one(item):
        info = item.lstat()
        row = [info.st_dev, info.st_ino, info.st_size, info.st_mode, info.st_mtime_ns, info.st_ctime_ns]
        if stat.S_ISLNK(info.st_mode):
            # A link keeps its own times when the file it points to is rebuilt, so the target is read as well.
            try:
                real = item.stat()
                row += [real.st_dev, real.st_ino, real.st_size, real.st_mode, real.st_mtime_ns, real.st_ctime_ns]
            except OSError:
                row.append(None)
        return row
    real = path.resolve()
    if real.is_dir():
        return [str(real), one(path),
                *([item.relative_to(real).as_posix(), one(item)] for item in sorted(real.rglob("*")))]
    return [str(real), one(path)]


def artifact_check_key(path, target, jdk, memo):
    """Everything the verification reads: the artifact, the whole store target, the JDK it uses (details) and Launch Tower's
    own verification code. Any change gives another key."""
    if "verifier" not in memo:
        memo["verifier"] = [digest(ROOT / name) for name in ARTIFACT_VERIFIER_FILES]
    return fingerprint([2, artifact_signature(path), target, jdk, memo["verifier"]])


def saved_artifact_check(db, key):
    try:
        row = db.execute("SELECT data,time FROM artifact_checks WHERE key=?", (key,)).fetchone()
    except sqlite3.Error:
        return None
    if not row:
        return None
    try:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(row["time"])
        values = json.loads(row["data"])
        if age.total_seconds() < 0 or age.total_seconds() > ARTIFACT_CHECK_HOURS * 3600:
            return None
        from builds import Artifact
        return Artifact(**values)
    except (ValueError, TypeError):
        return None


def save_artifact_check(db, key, artifact):
    """Best effort: a record that cannot be written only means the next view verifies again."""
    oldest = datetime.fromtimestamp(time.time() - ARTIFACT_CHECK_HOURS * 3600, timezone.utc).isoformat()
    try:
        with db:
            db.execute("DELETE FROM artifact_checks WHERE time < ?", (oldest,))
            db.execute("INSERT OR REPLACE INTO artifact_checks(key,data,time) VALUES (?,?,?)",
                       (key, encoded(artifact._asdict()), now()))
    except sqlite3.Error:
        pass


def verified_identity(path, target, db=None, memo=None):
    """file_identity. A view (`memo` given) reads the record of an earlier full verification of the same bytes and
    settings; anything else verifies in full and records the result for the next view."""
    if db is None or not path.exists():
        return file_identity(path, target)
    if memo is None:
        artifact = file_identity(path, target)
        save_artifact_check(db, artifact_check_key(path, target, artifact.jdk, {}), artifact)
        return artifact
    jdk = None
    if target["platform"] == "android" and path.suffix == ".aab":
        import builds
        settings = json.dumps([target.get("java_home"), os.environ.get("JAVA_HOME"), os.environ.get("PATH")])
        known = memo.setdefault("jdk", {})
        if settings not in known:
            known[settings] = builds.resolve_jdk(target)
        jdk = known[settings]
    key = artifact_check_key(path, target, jdk.details() if jdk else None, memo)
    if saved := saved_artifact_check(db, key):
        return saved
    artifact = file_identity(path, target, jdk=jdk) if jdk else file_identity(path, target)
    save_artifact_check(db, key, artifact)
    return artifact


def artifact_status(target, release, db=None, memo=None):
    path = Path(release["artifact"]) if release.get("artifact") else None
    if db is not None and (path is None or not path.exists()) and (uploaded := uploaded_record(db, target, release)):
        # ストアに上げた記録はあるが、手元に成果物がない。未登録・失敗とは別の状態として出す。
        return finding("artifact", "no_local_copy",
                       "ストアに上げた記録はありますが、手元の成果物（控え）がありません。"
                       + (f"登録していた場所: {path}。" if path else "") + "再提出には同じ署名の成果物が要ります。",
                       category="decision", uploaded=uploaded)
    if not release.get("artifact"):
        return finding("artifact", "pending", "署名済み成果物を登録するかビルドしてください。")
    import zipfile
    try:
        path = Path(release["artifact"])
        artifact = verified_identity(path, target, db, memo)
        if (artifact.bundle, artifact.version, artifact.build) != (target["bundle"], release["version"], release["build"]):
            raise ValueError("成果物のアプリID・版・ビルド番号が案件と一致しません。")
        manifests = {"privacy_manifests": artifact.manifests} if artifact.manifests else {}
        jdk = getattr(artifact, "jdk", None)
        jdk_detail = f"\nJDK: {jdk['home']}（Java {jdk['version']}、{jdk['architecture']}）" if jdk else ""
        return finding("artifact", "pass", "成果物の識別情報と署名を照合しました。" + jdk_detail,
                       sdk=artifact.sdk, sha256=artifact.sha256, format=path.suffix, **manifests,
                       **({"jdk": jdk} if jdk else {}))
    except (ValueError, OSError, zipfile.BadZipFile, subprocess.TimeoutExpired) as exc:
        message = str(exc) if type(exc) is ValueError else "成果物または検査ツールを確認してください。"
        return finding("artifact", "blocked", message)


def testing_scope(target, release):
    if release["platform"] == "ios" or (release["platform"] == "android" and release["track"] != "production"):
        return fingerprint(list(intake_identity(recorded_target(target)).values()))
    return None


def testing_status(db, target, release, scope):
    invite = observe(db, release, "test-invite", scope, "").get("url")
    channel = "TestFlight" if target["platform"] == "ios" else f"Google Play · {release['track']}"
    fields = {item["key"]: item["value"] for item in checklist(release, target)["fields"]}
    decisions = []
    artifact = artifact_status(target, release) if release.get("qa_gaps") else {}
    if artifact.get("state") == "pass":
        valid_scope = qa_gap_scope(target, release, artifact)
        entries = {(entry["device"], entry["operation"]): entry for entry in release["qa_gaps"] if entry["scope"] == valid_scope}
        decisions = [{key: entry[key] for key in ("device", "operation", "note", "decided_at")} for entry in entries.values()]
    readbacks = saved_readbacks(db, target, release, include_history=False)
    progress = test_progress(db, release, scope, readbacks["identity_conflicts"])
    return {"channel": channel, "invite": invite, "qa_decisions": decisions, "handoff": {
        "version": release["version"], "build": release["build"], "url": invite,
        "method": fields.get("delivery_method"), "tester_roster": fields.get("tester_roster"),
        "message": f"{channel} · {release['version']}（ビルド {release['build']}）" + (f"\n{invite}" if invite else ""),
    }, **progress}


def qa_gap_scope(target, release, artifact):
    return fingerprint([intake_identity(recorded_target(target)), release["id"], artifact.get("sha256"), release.get("test_plan"),
                        {key: release.get(key) for key in (*BASE, "region_scope")}])


def record_qa_gap(db, target, release, args):
    scope = testing_scope(target, release)
    if scope is None or args.operation not in release.get("test_plan", {}).get(args.device, ()):
        raise ValueError("対象版のQA計画に登録された端末と操作を指定してください。")
    artifact = artifact_status(target, release)
    if artifact["state"] != "pass" or not args.note.strip():
        raise ValueError("署名済み成果物を照合し、本人判断と残るリスクを記録してください。")
    privacy_text.refuse(args.note, "本人判断のメモ")
    conflicts = saved_readbacks(db, target, release, include_history=False)["identity_conflicts"]
    current = test_progress(db, release, scope, conflicts)
    if any(item["device"] == args.device and item["operation"] == args.operation and item["outcome"] == "blocked"
           for item in [*current["stages"]["qa"], *latest_qa_issues(current)]):
        raise ValueError("実施時に失敗した操作は、対応して再検証してください。")
    decision_scope = qa_gap_scope(target, release, artifact)
    decisions = release.get("qa_gaps", [])
    decisions.append({"device": args.device, "operation": args.operation, "note": args.note.strip(),
                      "decided_at": now(), "scope": decision_scope})
    release["qa_gaps"] = decisions
    save_config(db, "releases", release)
    return testing_status(db, target, release, scope)


def testing_section(db, target, release):
    scope = testing_scope(target, release)
    return {"testing": testing_status(db, target, release, scope)} if scope else {}


# The IDs that name the store record. `ids_filled` on a target says which of them were still empty when its records began.
SCOPE_IDS = ("store_id", "provider", "auth_env", "play_console_developer_id", "play_console_app_id")


def scope_ids(target):
    return {key: target[key] for key in SCOPE_IDS if target.get(key)}


def recorded_target(target):
    """The target as its saved records name it. Filling an ID that was empty does not make it another store record, so
    the records keep the name they began with. Once an ID is changed, or removed, the link no longer holds."""
    link = target.get("ids_filled")
    if not isinstance(link, dict) or link.get("after") != scope_ids(target):
        return target
    return {**{key: value for key, value in target.items() if key not in SCOPE_IDS}, **link["before"]}


def link_filled_ids(old, new):
    """Keep `ids_filled` on `new`, the edited form of the same target, when the edit only filled IDs that were empty."""
    new.pop("ids_filled", None)
    before, after = scope_ids(old), scope_ids(new)
    if old.get("bundle") != new.get("bundle") or any(after.get(key) != value for key, value in before.items()):
        return
    began = scope_ids(recorded_target(old))
    if began != after:
        new["ids_filled"] = {"before": began, "after": after}


def readback_scope(target):
    target = recorded_target(target)
    scope = [target["platform"], target["bundle"], target.get("store_id"), target.get("provider"), target.get("auth_env")]
    if "play_console_app_id" in target:
        scope.extend([target["play_console_developer_id"], target["play_console_app_id"]])
    return fingerprint(scope)


def saved_conditions(db, target, release):
    scopes = (readback_scope(target), fingerprint([readback_scope(target), release["id"]]))
    rows = db.execute("""SELECT * FROM store_conditions WHERE id IN (
        SELECT MAX(id) FROM store_conditions WHERE scope IN (?, ?) GROUP BY scope, field
        UNION
        SELECT MAX(id) FROM store_conditions WHERE scope IN (?, ?) AND value <> '"unknown"' GROUP BY scope, field
    ) ORDER BY id DESC""", (*scopes, *scopes))
    results = {}
    latest = {}
    for row in rows:
        key = row["field"]
        field, _, declaration = key.partition(".")
        entry = {"value": json.loads(row["value"]), "source": row["source"], "observed_at": row["time"]}
        if key in latest:
            entry["unavailable_since"] = latest[key]["observed_at"]
        latest[key] = entry
        if declaration:
            results.setdefault(field, {"fields": {}})["fields"][declaration] = entry
        else:
            results[field] = entry
    return results


def save_conditions(db, target, release, args):
    values = validate_requirements(json.loads(args.values_json), release["platform"])
    source = console_source(args.source, target, app_required=bool(values.keys() - {"account", "agreements"}))
    app_scope = readback_scope(target)
    # The provider name is for Transporter. On the App Store the Apple ID alone names the app, as `store-ids` says.
    needed = ("store_id", "provider") if release["platform"] == "android" else ("store_id",)
    missing = [name for name in needed if not target.get(name)]
    if missing:
        raise ValueError(f"アプリ設定に {' と '.join(missing)} が未登録です。"
                         "store_id はストアのアプリID" + ("、provider はストアアカウントを表す半角の識別子"
                         "（英数字・ハイフン・ピリオド・アンダースコア。例: my-play-account）" if "provider" in missing else "") + "です。"
                         "管理画面で照合したうえで `store-ids <ID> --values-json` などで登録してください。")
    release_scope = fingerprint([app_scope, release["id"]])
    timestamp = now()
    with db:
        for key, value in values.items():
            scope = app_scope if key in APP_CONDITIONS else release_scope
            entries = ({f"declarations.{name}": status for name, status in value.items()}
                       if key == "declarations" and isinstance(value, dict) else {key: value})
            if key == "declarations" and value == "unknown":
                raise ValueError("取得できなかった申告は項目名と unknown を記録してください。")
            db.executemany("INSERT INTO store_conditions(scope,field,value,source,time) VALUES (?,?,?,?,?)",
                           [(scope, name, encoded(status), source, timestamp) for name, status in entries.items()])
    return saved_conditions(db, target, release)


def conditions_report(release, saved):
    rows = [{"key": key, "title": title, **saved.get(key, {"value": "unknown"})}
            for key, (title, _) in STORE_CONDITIONS.items()
            if release["platform"] == "android" or key not in {"production_access", "minimum_testers", "minimum_days", "opted_in_testers"}]
    if release["platform"] != "android":
        rows.append({"key": "apple_territories", "title": "Appleのアプリ配信地域設定（ストア地域ID）",
                     **saved.get("apple_territories", {"value": "unknown"})})
    return rows


def saved_readbacks(db, target, release, *, include_history=True):
    scope = readback_scope(target)
    # Installation and app settings describe the same device/build across Play tracks;
    # publishing and participation are still facts about a single track only.
    scoped = """WITH scoped AS (
        SELECT * FROM readbacks WHERE scope=? AND (release=? OR (
            kind IN ('device','running_app') AND release IN (
                SELECT id FROM releases WHERE json_extract(data,'$.app')=? AND json_extract(data,'$.platform')=?
                AND json_extract(data,'$.version')=? AND json_extract(data,'$.build')=?)))
    ) """
    parameters = (scope, release["id"], release.get("app"), release["platform"], release["version"], release["build"])
    current = {"devices": {}, "running_apps": {}, "latest_attempts": {}}
    query = scoped + """SELECT kind,subject,data,time FROM scoped WHERE id IN (
                   SELECT COALESCE(MAX(CASE WHEN json_extract(data,'$.outcome') <> 'unconfirmed' THEN id END), MAX(id))
                   FROM scoped GROUP BY kind,subject
               )"""
    for row in db.execute(query, parameters):
        detail = {"observed_at": row["time"], **json.loads(row["data"])}
        if row["kind"] in ("device", "running_app"):
            current["devices" if row["kind"] == "device" else "running_apps"][row["subject"]] = detail
        else:
            current[row["kind"]] = detail
    attempts = db.execute(scoped + """SELECT kind,subject,data,time FROM scoped WHERE id IN (
        SELECT MAX(id) FROM scoped GROUP BY kind,subject
    )""", parameters)
    for row in attempts:
        current["latest_attempts"].setdefault(row["kind"], {})[row["subject"]] = {
            "observed_at": row["time"], **json.loads(row["data"])}
    current["identity_conflicts"] = {
        row["subject"]: {"id": row["id"], "observed_at": row["time"]}
        for row in db.execute(scoped + """SELECT id,subject,time FROM scoped WHERE id IN (
          SELECT MAX(id) FROM scoped WHERE kind IN ('device','running_app')
          AND json_extract(data,'$.outcome') IN ('mismatch','not_installed') GROUP BY subject)""", parameters)
    }
    if include_history:
        return {**current, "history": [
            {"id": row["id"], "kind": row["kind"], "subject": row["subject"], "observed_at": row["time"],
             "release_id": row["release"], **json.loads(row["data"])}
            for row in db.execute(scoped + "SELECT * FROM scoped ORDER BY id DESC LIMIT 20", parameters)
        ]}
    return current


def save_readback(db, target, release, kind, subject, result):
    with db:
        db.execute("INSERT INTO readbacks (release,scope,kind,subject,data,time) VALUES (?,?,?,?,?,?)",
                   (release["id"], readback_scope(target), kind, subject, encoded(result), now()))


APPLE_RESULTS = "apple_results"
APPLE_WAIT_LIMIT = 3600
APPLE_WAIT_INTERVAL = 60


def apple_results_scope(target, release):
    return fingerprint([readback_scope(target), release["id"], release["version"], release["build"]])


def save_store_reading(db, target, release, phase, result):
    """Keep one store reading: the version state as a readback, then Apple's processing and review results as evidence
    of this release. An unconfirmed result is returned but not recorded, so the last confirmed one stays."""
    results = result.pop("apple_results", None)
    save_readback(db, target, release, phase + "_store", "", result)
    if results and results.get("outcome") == "observed":
        data = {key: value for key, value in results.items() if key not in ("summary", "state", "name")}
        record(db, release, APPLE_RESULTS, apple_results_scope(target, release), results["state"],
               {**data, "message": results["summary"], "phase": phase, "observed_at": now()})
    return results


def saved_apple_results(db, target, release):
    if release["platform"] not in ("ios", "macos"):
        return None
    found = observe(db, release, APPLE_RESULTS, apple_results_scope(target, release), "")
    return None if found["state"] in ("pending", "stale") else found


def apple_results_phase(target, release, phase):
    phase = phase or ("production" if release["track"] == "production" else "test")
    if phase == "production" and release["track"] != "production" or phase == "test" and testing_scope(target, release) is None:
        raise ValueError("案件のストア工程と照会種別が一致しません。")
    return phase


def read_apple_results(db, profile, release, phase=None, wait=0, *, sleep=None, clock=None):
    """Read Apple's processing of the build and, for production, App Review, and keep the result as evidence.
    Read-only. With `wait`, read again every minute while Apple is still processing, for at most that many seconds."""
    target = profile["targets"][release["platform"]]
    if release["platform"] not in ("ios", "macos"):
        raise ValueError("Appleの対象版を選んでください。")
    if not registration_matches(release, target):
        raise ValueError(REGISTRATION_CHANGED)
    if type(wait) is not int or not 0 <= wait <= APPLE_WAIT_LIMIT:
        raise ValueError(f"待つ時間は0から{APPLE_WAIT_LIMIT}秒の整数で指定してください。")
    phase = apple_results_phase(target, release, phase)
    sleep, clock = sleep or time.sleep, clock or time.monotonic
    deadline, readings = clock() + wait, 0
    # Transporterの送信を受け付けた直後は、ビルドがまだ一覧に現れないことがある。そのときだけ未確認も待つ。
    sent = any(row["state"] == "requested" for row in history(db, release, "upload-build"))
    while True:
        result = store_readback(target, release, phase)
        readings += 1
        results = save_store_reading(db, target, release, phase, result)
        if result["outcome"] != "observed" or not results or results.get("outcome") != "observed":
            message = result.get("message") or (results or {}).get("message") or "ビルド処理と審査の結果を読み取れません。"
            return {"state": "unconfirmed", "message": message, "readings": readings,
                    "previous": saved_apple_results(db, target, release),
                    "browser": [apple_results.BUILD_SCREEN] + ([apple_results.REVIEW_SCREEN] if phase == "production" else [])}
        stage = results["processing"]["stage"]
        remaining = deadline - clock()
        if remaining <= 0 or not (stage == "processing" or stage == "not_found" and sent):
            break
        sleep(min(APPLE_WAIT_INTERVAL, remaining))
    found = saved_apple_results(db, target, release)
    steps = []
    attached = phase == "production" and result.get("build") == release["build"] and result.get("build_state") == "VALID"
    if not attached and (task := apple_build_step(release, found, phase)):
        steps.append(task)
    if results.get("review", {}).get("stage") == "rejected":
        steps.append(rejection_step(release["id"], result.get("state"), found))
    return {"state": results["state"], "message": results["summary"], "phase": phase, "readings": readings,
            "observed_at": found["observed_at"], "processing": results["processing"],
            **({"review": results["review"]} if "review" in results else {}), "steps": steps}


def replace_profile(db, app, profile, updated):
    """プロファイルを差し替え、確認の対象が変わらない版には保存済みの確認を引き継ぐ。引き継いだ版のIDを返す。"""
    before = {platform: intake_identity(target) for platform, target in profile["targets"].items()}
    after = {platform: intake_identity(target) for platform, target in updated["targets"].items()}
    for platform, target in updated["targets"].items():
        if platform in profile["targets"]:
            link_filled_ids(profile["targets"][platform], target)
    save_config(db, "profiles", updated)
    carried = []
    for row in list(db.execute("SELECT data FROM releases")):
        release = json.loads(row["data"])
        platform = release["platform"]
        if release["app"] != app or before.get(platform) == after.get(platform):
            continue
        # Filling an ID that was unknown is not a different store target, so saved answers stay valid.
        if release.get("registration_identity", before[platform]) == before[platform]:
            release["registration_identity"] = after[platform]
            if release.get("intake", {}).get("identity") == before[platform]:
                release["intake"]["identity"] = after[platform]
            save_config(db, "releases", release)
            carried.append(release["id"])
    return carried


def app_purchases(db, release, target):
    """Whether the app sells anything, for a release that is not asked: the production release of the same version, else
    the newest production release of the app on that store, else products saved on the profile. None when unknown."""
    rows = [json.loads(row["data"]) for row in db.execute(
        "SELECT data FROM releases WHERE json_extract(data,'$.app')=? AND json_extract(data,'$.platform')=? "
        "AND json_extract(data,'$.track')='production' ORDER BY rowid DESC", (release["app"], release["platform"]))]
    for candidate in sorted(rows, key=lambda item: item.get("version") != release.get("version")):
        if type(candidate.get("purchases")) is bool:
            return candidate["purchases"]
    return True if target.get("products") else None


def another_app(existing, profile, *, strict=True):
    """Whether a saved profile under the same ID is another app. Strict (start): a different folder or a different
    Bundle ID on a shared platform. Not strict (register, which also edits a profile): both differ."""
    def folder_of(value):
        return Path(value["repo"]).expanduser().resolve() if isinstance(value.get("repo"), str) and value["repo"] else None
    other_folder = folder_of(existing) != folder_of(profile)
    shared = set(existing.get("targets", {})) & set(profile.get("targets", {}))
    other_bundle = any(existing["targets"][platform].get("bundle") != profile["targets"][platform].get("bundle")
                       for platform in shared) or not shared
    return (other_folder or other_bundle) if strict else (other_folder and other_bundle)


def internal_id_taken(db, folder, app, profile):
    """Who already uses this internal ID, when it is not this app: a registered app, or the files another app's
    `start --finish` wrote and never registered (only a different folder counts there: the same folder is this
    draft, written again after an answer changed)."""
    row = db.execute("SELECT data FROM profiles WHERE id=?", (app,)).fetchone()
    if row and another_app(json.loads(row["data"]), profile):
        return "登録済みの別のアプリ（フォルダ、Bundle ID、対象ストアのどれかが違う）"
    written = folder / "starts" / app / "profile.json"
    if not row and written.exists():
        try:
            earlier = json.loads(written.read_text())
        except (OSError, ValueError):
            earlier = {}
        if not isinstance(earlier, dict) or Path(str(earlier.get("repo", ""))).expanduser().resolve() != Path(profile["repo"]).expanduser().resolve():
            return "未登録の別のアプリの登録用ファイル（別のフォルダ）"
    return None


# `start` の登録後に出す続きの案内。
REGISTERED_NEXT = "ストア画面でアプリを作ったら、その直後に `store-ids {app}` で不足しているIDと確認場所を表示し、`--values-json` で登録します（Play は開発者IDとアプリID。未登録だと `record-readback` が失敗します）。続きは `resume <ID>` と `kickoff <ID>` で進めます。"


def write_start_files(folder, db, draft):
    """Write the profile, the release files and an empty listing from a draft's answers. A listing file that exists is
    never overwritten. Returns the saved draft, the app ID, the folder, the release file names and the files created."""
    app, profile, releases = guide.files(draft["answers"])
    refuse_taken_id(db, folder, app, profile)
    target_folder = folder / "starts" / app
    target_folder.mkdir(parents=True, exist_ok=True)
    (target_folder / "profile.json").write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n")
    for name, release in releases.items():
        (target_folder / name).write_text(json.dumps(release, ensure_ascii=False, indent=2) + "\n")
    # 掲載原稿の雛形。本人が書いた原稿を消さないよう、すでにあるファイルは上書きしない。
    created = []
    for name, text in guide.listing_files(draft["answers"]).items():
        path = target_folder / name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            created.append(name)
    (target_folder / guide.PACK_DIR).mkdir(exist_ok=True)
    draft = {**draft, "written": app}
    save_config(db, "settings", draft)
    return draft, app, target_folder, list(releases), created


def register_start(folder, db, draft):
    """Register the files `write_start_files` wrote. Returns the app ID and the release IDs."""
    app, profile, releases = guide.files(draft["answers"])
    if not draft.get("written"):
        raise ValueError("先に --finish で登録用ファイルを作り、内容を確認してください。")
    refuse_taken_id(db, folder, app, profile)
    if draft["written"] != app:
        raise ValueError("回答が変わりました。もう一度 --finish で登録用ファイルを作り直してください。")
    target_folder = folder / "starts" / app
    execute(folder, db, argparse.Namespace(command="register", file=target_folder / "profile.json"))
    ids = [execute(folder, db, argparse.Namespace(command="release", file=target_folder / name))["id"] for name in releases]
    fill_build_settings(folder, db, app, account=True)
    save_config(db, "settings", {**draft, "registered": ids})
    return app, ids


def refuse_taken_id(db, folder, app, profile):
    if taken := internal_id_taken(db, folder, app, profile):
        raise ValueError(f"内部ID「{app}」は、{taken}が使っています。上書きしないよう止めました。"
                         "`start --id <別のID>` で別の内部IDを選んでから、もう一度実行してください（内部IDはストアには出ません。go でも --id が使えます）。")


def save_targets(folder, db, app, profile, updated):
    """Check an edited profile the way `register` does, then save it. Returns it with the releases carried over."""
    check = folder / f".profile-{app}.json"
    check.write_text(json.dumps({**updated, "targets": {
        platform: {key: value for key, value in target.items() if key not in ("platform", "ids_filled")}
        for platform, target in updated["targets"].items()}}))
    try:
        updated = profile_from(check)
    finally:
        check.unlink(missing_ok=True)
    return updated, replace_profile(db, app, profile, updated)


def settings_by_hand(profile, values):
    """Build settings a person or an agent decided, checked. {platform: {key: value}}"""
    if not isinstance(values, dict) or not values or values.keys() - profile["targets"].keys():
        raise ValueError("プロファイルにある対象ストア（ios・android・macos）ごとに値を指定してください。")
    for platform, given in values.items():
        allowed = build_settings.BY_HAND["android" if platform == "android" else "apple"]
        if not isinstance(given, dict) or not given or given.keys() - set(allowed):
            raise ValueError(f"{platform}に指定できる項目は {', '.join(allowed)} です。IDや証明書は store-ids で登録します。")
        for key, value in given.items():
            if not isinstance(value, str) or not value.strip() or len(value) > 400 or not value.isprintable():
                raise ValueError("値の形式を確認してください。")
            if key == "gradle_task" and not build_settings.TASK.match(value):
                raise ValueError("gradle_task は :app:bundleRelease のような、AABを作るタスクを指定してください。")
            if key in ("project", "workspace", "export_options") and not Path(absolute(profile["repo"], value)).exists():
                raise ValueError(f"{key} の場所が見つかりません。")
    return values


def fill_build_settings(folder, db, app, *, account=False, given=None):
    """Fill the build settings the project's own files settle, for a registered app, and say what is still open. A value
    that is set is replaced only by one given here. Nothing is built."""
    with lock(folder / (app + ".lock")):
        profile = fetch(db, "profiles", app)
        given = settings_by_hand(profile, given) if given is not None else {}
        others = [(item["name"], target) for item in (json.loads(row["data"]) for row in db.execute("SELECT data FROM profiles ORDER BY id"))
                  if item["id"] != app for target in item["targets"].values()]
        updated, report, written = json.loads(json.dumps(profile)), {}, {}
        before = {platform: build_settings.artifact_pattern(profile["repo"], target) for platform, target in profile["targets"].items()}
        for platform, target in updated["targets"].items():
            target.update(given.get(platform, {}))
            found = build_settings.derive(profile["repo"], target, folder / "builds" / app / platform, others, account=account)
            target.update(found["values"])
            written.update(found["files"])
            report[platform] = {"filled": [{"key": key, "value": value, "evidence": found["evidence"][key]}
                                           for key, value in found["values"].items()], "open": found["open"]}
        for path, data in written.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        if updated != profile:
            updated, _ = save_targets(folder, db, app, profile, updated)
        for row in list(db.execute("SELECT data FROM releases WHERE json_extract(data,'$.app')=?", (app,))):
            release = json.loads(row["data"])
            pattern = build_settings.artifact_pattern(updated["repo"], updated["targets"][release["platform"]])
            current = release.get("artifact_pattern")
            if pattern and current != pattern and (not current and not release.get("artifact") or current and current == before[release["platform"]]):
                release["artifact_pattern"] = pattern
                save_config(db, "releases", release)
                report[release["platform"]].setdefault("artifact_pattern", pattern)
        return report


def find_registered(db, target):
    """The registered app a folder or an app ID names, or None. One folder can hold two apps: then the ID is needed."""
    profiles = [json.loads(row["data"]) for row in db.execute("SELECT data FROM profiles ORDER BY id")]
    if named := next((item for item in profiles if item["id"] == target), None):
        return named
    path = Path(target).expanduser().resolve()
    found = [item for item in profiles if Path(item["repo"]).expanduser().resolve() == path]
    if len(found) > 1:
        raise ValueError(f"このフォルダには登録済みのアプリが複数あります。フォルダの代わりにアプリIDを指定してください: {', '.join(item['id'] for item in found)}")
    return found[0] if found else None


def go(folder, db, args):
    """`go`: one sheet of answers, then everything that can run, then what is left divided by who does it."""
    profile = find_registered(db, args.target)
    if profile is None:
        path = Path(args.target).expanduser()
        if not path.is_dir():
            raise ValueError("アプリのフォルダか、登録済みのアプリIDを指定してください。")
        result = go_register(folder, db, args, path.resolve())
        if isinstance(result, dict):
            return {"go": result}
        profile = fetch(db, "profiles", result)
    elif args.accept:
        raise ValueError("このアプリは登録済みです。--accept は要りません。")
    elif args.answers_json is not None:
        start_missing(folder, db, argparse.Namespace(app=profile["id"], missing=True, finish=False, register=False,
                                                     answers_json=args.answers_json))
        profile = fetch(db, "profiles", profile["id"])
    return {"go": go_run(folder, db, args, profile)}


def go_register(folder, db, args, repo):
    """The sheet while something is still to be answered or seen, or the app ID once it is registered."""
    identifier = autopilot.draft_id(repo)
    draft = saved_setting(db, identifier) or {}
    if draft.get("registered") or not draft:
        draft = {"id": identifier, "answers": {"repo": str(repo)}}
    if args.app_id is not None:
        draft = {**guide.choose_id(draft, args.app_id), "id": identifier}
        save_config(db, "settings", draft)
    known = autopilot.account_answers(
        [json.loads(row["data"]) for row in db.execute("SELECT data FROM profiles ORDER BY id")],
        [json.loads(row["data"]) for row in db.execute("SELECT data FROM releases ORDER BY id")])
    page = autopilot.sheet(draft, known)
    if args.answers_json is not None or args.accept:
        if args.accept != page["confirmation"]:
            raise ValueError("回答は、表示した確認票を本人が見た後に、その確認値を --accept に付けて保存します。"
                             "確認値が違う場合は、内容が変わっています。`go <フォルダ>` で表示し直してください。")
        try:
            answers = json.loads(args.answers_json or "{}")
        except ValueError:
            raise ValueError("回答をJSONオブジェクトで指定してください。") from None
        draft = autopilot.accept(draft, page, answers)
        save_config(db, "settings", draft)
        page = autopilot.sheet(draft, known)
        # What was not on the sheet the person saw (a value worked out from a changed answer) is shown before registering.
        if not page["ask"] and not page["recommended"]:
            if draft["answers"].get("bundle_confirm") != "yes":
                draft = {**guide.update(draft, {"bundle_confirm": "yes"}), "id": identifier, "extra": draft["extra"]}
            draft, app, *_ = write_start_files(folder, db, draft)
            _, ids = register_start(folder, db, draft)
            for release_id in ids:
                release = fetch(db, "releases", release_id)
                answers = autopilot.release_answers(draft["extra"], draft["answers"], release)
                if release["track"] == "production" and answers:
                    save_answers(release, fetch(db, "profiles", app)["targets"][release["platform"]], answers, now())
                    save_config(db, "releases", release)
            return app
    platforms = guide.platforms_of(page["working"]["answers"])
    mac = apple_signing.checks(platforms, build_settings.distribution_team()) if {"ios", "macos"} & set(platforms) else []
    return {"state": "answers_needed", "folder": str(repo), "confirmation": page["confirmation"],
            **({"mac_setup": mac} if mac else {}),
            "recommended": page["recommended"], "questions": page["ask"], "followups": page["followups"],
            "follows": page["follows"], "fixed_after_creation": page["fixed"],
            "owner_steps": [text for text, _ in guide.owner_steps(page["working"]["answers"])]
            if guide.platforms_of(page["working"]["answers"]) else [],
            "next": ("mac_setup で state が missing の項目は、このMacで本人がすぐに用意するものです。what（何か）と next（手順）を最初に伝えてください。"
                     if any(row["state"] == "missing" for row in mac) else "") +
                    "推奨値（recommended）、質問（questions）、答えによって加わる質問（followups）、自動で決まる値の規則（follows）、作成後に変えられない値（fixed_after_creation）を、1回でまとめて本人に見せてください。"
                    "本人が答えたら `go <フォルダ> --accept <confirmation> --answers-json '{...}'` で登録し、そのまま手元の作業まで進みます。"
                    "推奨値を直すときも、同じ --answers-json に書きます。"}


def go_run(folder, db, args, profile):
    """Run what can run for every current version of the app. Nothing is written to a store without --to-store, and a
    submission still needs the person's approval (per version, or the standing one)."""
    releases = [json.loads(row["data"]) for row in db.execute(
        "SELECT data FROM releases WHERE json_extract(data,'$.app')=? AND COALESCE(json_extract(data,'$.archived'),0)=0 ORDER BY id",
        (profile["id"],))]
    if not releases:
        raise ValueError("このアプリには、進められる版がありません。新しい版は update で登録してください。")
    to_store = bool(args.to_store)
    settings = fill_build_settings(folder, db, profile["id"])
    profile = fetch(db, "profiles", profile["id"])
    releases = [fetch(db, "releases", release["id"]) for release in releases]
    # The store texts the app folder already holds go into the listing files that are still empty, before the audit reads them.
    taken = {release["id"]: filled for release in releases if release.get("metadata")
             and (filled := existing_listing.fill(profile["repo"], release["platform"], profile["targets"][release["platform"]]["locales"],
                                                  release["metadata"]))}
    # What signing needs is checked before the first build, so the person hears of it now and not after an archive.
    unbuilt = [release for release in releases if release["platform"] != "android"
               and profile["targets"][release["platform"]]["build_method"] != "ci"
               and not (release.get("artifact") and Path(release["artifact"]).exists())]
    targets = [profile["targets"][release["platform"]] for release in unbuilt]
    mac = apple_signing.checks({release["platform"] for release in unbuilt},
                               next((target["team_id"] for target in targets if target.get("team_id")), None),
                               ask_apple=any(apple_signing.automatic(target.get("export_options")) for target in targets),
                               bundles={release["platform"]: target.get("bundle") for release, target in zip(unbuilt, targets)
                                        if target["build_method"] == "xcode" and apple_signing.automatic(target.get("export_options"))}
                               ) if unbuilt else []
    waiting = {release["id"]: apple_signing.steps(mac, release["platform"]) for release in unbuilt}
    rows, done, warnings, held, built = [], [], [], False, {}
    for release in releases:
        def run(**flags):
            options = {"phase": None, "prepare": True, "run": True, "store": False, "build_missing": False, "apply_drafts": False,
                       "upload_build": False, "submit": False, "device": None, "device_id": None, **flags}
            return execute(folder, db, argparse.Namespace(command="resume", id=release["id"], **options))["resume"]
        try:
            same = (release["platform"], release["version"], release["build"])
            if same in built and not release.get("artifact"):
                # The same version on another track ships the same file. The artifact check still reads it for this release.
                release["artifact"] = built[same]
                save_config(db, "releases", release)
            result = run()
            progress = list(result.get("progress", []))
            checks = {item["name"]: item["state"] for item in result.get("checks", [])}
            # An artifact made before the source findings are fixed has to be made again, so the build waits for them.
            clear = not {"source", "build_preflight"} & {name for name, state in checks.items() if state == "blocked"}
            build_now = (not args.no_build and checks.get("artifact") in ("pending", "blocked") and clear
                         and not waiting.get(release["id"]))
            held |= not args.no_build and checks.get("artifact") in ("pending", "blocked") and not clear
            if build_now:
                wait_for_host((10 if getattr(args, "wait", None) is None else args.wait) * 60,
                              waiting=lambda: announce("build_wait", release))
            if build_now or to_store:
                result = run(build_missing=build_now, store=to_store, apply_drafts=to_store, upload_build=to_store,
                             submit=to_store)
                progress += result.get("progress", [])
            release = fetch(db, "releases", release["id"])
            if any(item["name"] == "artifact" and item["state"] == "pass" for item in result.get("checks", [])):
                built[same] = release["artifact"]
        except (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.TimeoutExpired) as exc:
            message = str(exc) if isinstance(exc, ValueError) else "案件の登録・設定を確認してください。"
            done.append({"id": release["id"], "progress": [{"check": "resume", "outcome": "unconfirmed", "message": message}]})
            continue
        rows.append((release, profile["targets"][release["platform"]], [*waiting.get(release["id"], []), *result.get("steps", [])]))
        done.append({"id": release["id"], "state": result["state"], "progress": progress})
        warnings += version_warnings(profile, release).get("version_warnings", [])
    left = autopilot.handoff(rows, profile["repo"])
    # Answers that stand for work still to do (an address to make, a page to publish) are in `left` already.
    missing = [item for item in guide.missing_report(profile, releases[0])["missing"] if item["key"] not in autopilot.FOLLOWS]
    failed = [item["id"] for item in done if "state" not in item]
    return {"state": "in_progress" if rows else "unconfirmed", "app": profile["id"], "releases": done, "left": left,
            **({"unanswered": [{"key": item["key"], "title": item["title"]} for item in missing]} if missing else {}),
            **({"version_warnings": warnings} if warnings else {}),
            **({"listing_taken": {"files": taken, "note": "アプリのフォルダにある文章を、空だった原稿へそのまま写しました。いまのアプリと合うか読み直してください。"}}
               if taken else {}),
            **({"build_settings": settings} if any(item["filled"] or item["open"] for item in settings.values()) else {}),
            **({"mac_setup": mac} if mac else {}),
            **({"build_held": "ソースか配布設定の指摘を直すまで、ビルドは後回しにしました。"} if held else {}),
            "store": "ストアの照会・ビルド投入・下書き反映のうち、進められるものを実行しました。結果は releases の progress にあります。審査送信は、本人の承認があるときだけです。" if to_store else
                     "ストアには接続していません。--to-store を付けると、ストアの照会・ビルド投入・下書き反映まで進め、本人の承認があれば審査へ送信します。",
            "next": (f"照合できない版があります: {', '.join(failed)}。" if failed else "") + autopilot.outcome(left)}


def start_missing(folder, db, args):
    if not (args.app and args.missing):
        raise ValueError("登録済みのアプリに足りない質問を出すには、--app <アプリID> と --missing を一緒に指定してください。")
    if args.finish or args.register:
        raise ValueError("--missing は --finish・--register とは一緒に使えません。")
    with lock(folder / (args.app + ".lock")):
        profile = fetch(db, "profiles", args.app)
        row = db.execute("SELECT data FROM releases WHERE json_extract(data,'$.app')=? ORDER BY id", (args.app,)).fetchone()
        if not row:
            raise ValueError("このアプリには登録済みの版がありません。")
        release = json.loads(row["data"])
        if args.answers_json is None:
            return {"start_missing": guide.missing_report(profile, release)}
        try:
            answers = json.loads(args.answers_json)
        except ValueError:
            raise ValueError("回答をJSONオブジェクトで指定してください。") from None
        updated, added, kept = guide.apply_missing(profile, release, answers)
        carried = []
        if added:
            check = folder / f".start-missing-{args.app}.json"
            check.write_text(json.dumps({**updated, "targets": {
                platform: {key: value for key, value in target.items() if key not in ("platform", "ids_filled")}
                for platform, target in updated["targets"].items()}}))
            try:
                updated = profile_from(check)
            finally:
                check.unlink(missing_ok=True)
            carried = replace_profile(db, args.app, profile, updated)
        return {"start_missing": {**guide.missing_report(updated, release), "added": added,
                                  "kept_unchanged": kept, "releases_updated": carried}}


VERSION_STATE_ITEMS = (*storestate.DECLARATION_ITEMS,
                       *(item for item, (_, level) in storestate.OWN_ITEMS.items() if level == "release"))


def version_scopes(db, release):
    """The scopes a release's own store readings sit under: the current target's version scope, and the one each saved
    version-level reading was written with (changing a store ID later changes the app scope)."""
    marks = ",".join("?" * len(VERSION_STATE_ITEMS))
    scopes = {row["scope"] for row in db.execute(
        f"SELECT DISTINCT scope FROM store_states WHERE release=? AND item IN ({marks}) AND item NOT IN ({','.join('?' * len(storestate.DECLARATION_ITEMS))})",
        (release["id"], *VERSION_STATE_ITEMS, *storestate.DECLARATION_ITEMS))}
    try:
        target = fetch(db, "profiles", release["app"])["targets"][release["platform"]]
        scopes.add(fingerprint([readback_scope(target), release["id"]]))
    except (KeyError, ValueError, TypeError):
        pass
    return sorted(scopes)


def archive_releases(folder, db, args):
    """版を一覧から外す（既定）、戻す、または確認つきで台帳から消す。台帳は書き換えるが、ストアには何も送らない。"""
    if args.app:
        rows = [json.loads(row["data"]) for row in db.execute("SELECT data FROM releases WHERE json_extract(data,'$.app')=? ORDER BY id", (args.id,))]
    else:
        rows = [fetch(db, "releases", args.id)]
    if not rows:
        raise ValueError("対象の版が見つかりません。`list` でIDを確認してください。")
    ids = [row["id"] for row in rows]
    if args.delete or args.confirm_delete:
        if args.restore:
            raise ValueError("--restore と --delete は同時に指定できません。")
        if not args.confirm_delete:
            return {"archive": {"state": "confirm_required", "releases": ids,
                                "message": "完全な削除です。版の記録・証跡・読み戻し・テスト結果と、この版について画面から読み戻した申告・条件を台帳から消し、元に戻せません"
                                           "（プロファイル、ファイル、アカウント・契約などアプリ単位の読み戻しは残ります）。"
                                           "一覧から外すだけなら `archive` だけで足ります。消すなら同じIDを --confirm-delete に渡してください。"}}
        if args.confirm_delete != args.id:
            raise ValueError("--confirm-delete には、対象と同じIDを渡してください。")
        with lock(folder / (rows[0]["app"] + ".lock")), db:
            for release in rows:
                identifier = release["id"]
                for table in ("evidence", "operations", "test_observations", "readbacks"):
                    db.execute(f"DELETE FROM {table} WHERE release=?", (identifier,))
                # Readings kept for this version (declarations, listing text, pricing, the version's store conditions)
                # go with it, so registering the same ID again starts clean. Readings about the app itself (account,
                # agreements, the health or finance declarations) stay: the app and its profile are not removed.
                for scope in version_scopes(db, release):
                    db.execute("DELETE FROM store_conditions WHERE scope=?", (scope,))
                db.execute(f"DELETE FROM store_states WHERE release=? AND item IN ({','.join('?' * len(VERSION_STATE_ITEMS))})",
                           (identifier, *VERSION_STATE_ITEMS))
                db.execute("DELETE FROM releases WHERE id=?", (identifier,))
                if not db.execute("SELECT 1 FROM releases WHERE json_extract(data,'$.app')=? AND json_extract(data,'$.platform')=?",
                                  (release["app"], release["platform"])).fetchone():
                    db.execute("DELETE FROM settings WHERE id=?", (standing.setting_id(release),))
        return {"archive": {"state": "deleted", "releases": ids}}
    changed = []
    with lock(folder / (rows[0]["app"] + ".lock")):
        for identifier in ids:
            # Read again under the lock: another command may have saved the release since it was listed above.
            release = fetch(db, "releases", identifier)
            if bool(release.get("archived")) == (not args.restore):
                continue
            if args.restore:
                release.pop("archived", None)
            else:
                release["archived"] = now()
            save_config(db, "releases", release)
            changed.append(release["id"])
    return {"archive": {"state": "restored" if args.restore else "archived", "releases": changed, "unchanged": [i for i in ids if i not in changed]}}


def version_warnings(profile, release, *seen):
    """登録した版（と読み戻した版）が、ソースの版名と食い違うときの警告。保存や判定は変えない。"""
    platform = "android" if release["platform"] == "android" else "apple"
    warnings = []
    for version in dict.fromkeys([release["version"], *seen]):
        for text in source_version.mismatch(profile.get("repo"), platform, version):
            if text not in warnings:
                warnings.append(text)
    return {"version_warnings": warnings} if warnings else {}


def record_identity(db, target, release, args):
    if args.surface in ("test_store", "production_store"):
        if args.device or not args.source or not args.state or not args.build:
            raise ValueError("対象ストアの状態・ビルド・管理画面URLを指定してください。")
        if ((args.surface == "test_store" and testing_scope(target, release) is None)
                or (args.surface == "production_store" and release["track"] != "production")):
            raise ValueError("案件のストア工程と照会種別が一致しません。")
        source = console_source(args.source, target, app_required=True)
        result = {"source": "console", "reference": source, "outcome": "observed", "state": token(args.state),
                  "build": token(args.build), "version": token(args.version)}
        if args.version != release["version"]:
            raise ValueError("管理画面で対象の版を確認してください。")
        save_readback(db, target, release, args.surface, "", result)
    else:
        if not args.device or not args.device.strip() or not args.note or not args.note.strip() or not args.build:
            raise ValueError("端末名、表示された版・ビルドと確認方法を指定してください。")
        privacy_text.refuse(args.note, "確認方法")
        version, build = token(args.version), token(args.build)
        matches = (version, build) == (release["version"], release["build"])
        result = {"source": "app_settings" if args.surface == "running_app" else "device_manual",
                  "outcome": "matches" if matches else "mismatch", "version": version, "build": build,
                  "message": args.note.strip()}
        save_readback(db, target, release, args.surface, args.device.strip(), result)
    return saved_readbacks(db, target, release)


def store_state_scopes(target, release):
    app_scope = readback_scope(target)
    return app_scope, fingerprint([app_scope, release["id"]])


def store_state_inputs(release, keys):
    """What each own-table reading was compared with: the local listing folder and the release terms."""
    listing = None
    if release.get("metadata") and Path(release["metadata"]).is_dir():
        listing = tree_digest(Path(release["metadata"]))
    terms = [release.get(key) for key in ("regions", "price", "purchases", "publication", "first")]
    return {"listing_text": fingerprint([listing]) if listing else "", "pricing": fingerprint(terms)}


def store_state_report(db, target, release):
    app_scope, release_scope = store_state_scopes(target, release)
    return storestate.report(db, release, app_scope, release_scope, store_state_inputs(release, None))


# How long a reading of managed publishing is relied on. Launch Tower's own choice: anyone with access can turn it off.
MANAGED_READING = timedelta(hours=24)


def managed_publishing(db, target, release):
    """True or False as last read from the Publishing overview, or None without a recent reading."""
    row = next((row for row in store_state_report(db, target, release) if row["item"] == "managed_publishing"), None)
    if not row or datetime.now(timezone.utc) - datetime.fromisoformat(row["observed_at"]) > MANAGED_READING:
        return None
    return row["value"] == "on"


def play_production(target, release):
    """Whether this version's production draft and submission go through the Play API. A first release never does."""
    return bool(release["platform"] == "android" and target.get("play_staging") and release["track"] == "production"
                and release.get("first") is False)


def record_store_state(db, target, release, args):
    """Take one item that was read back from the store's own screen into the ledger, with the console URL it came from.
    Declarations go to the existing store conditions and the version state to the store readbacks, so `resume` reads
    them the way it reads any store reading. Nothing here approves, submits or publishes."""
    if not args.item:
        return {"store_states": store_state_report(db, target, release), "items": storestate.known()}
    item = storestate.canonical(args.item)
    if item not in storestate.known():
        raise ValueError("項目は次のいずれかを指定してください: " + "、".join(storestate.known()))
    if not args.source:
        raise ValueError("読み戻した管理画面のURLを --source で指定してください。")
    value = storestate.check_value(item, args.value)
    note = storestate.check_note(args.note)
    if item == storestate.RELEASE:
        surface = "production_store" if release["track"] == "production" else "test_store"
        if surface == "test_store" and testing_scope(target, release) is None:
            raise ValueError("案件のストア工程と照会種別が一致しません。")
        record_identity(db, target, release, argparse.Namespace(
            surface=surface, device=None, source=args.source, state=token(storestate.release_state(release["platform"], value)),
            build=args.build, version=args.version, note=None))
    elif item in storestate.DECLARATION_ITEMS:
        save_conditions(db, target, release, argparse.Namespace(
            values_json=json.dumps({"declarations": {item: value}}), source=args.source))
        _, release_scope = store_state_scopes(target, release)
        storestate.save(db, release, release_scope, item, value, console_source(args.source, target), note, "", now())
    else:
        source = console_source(args.source, target, app_required=True)
        if item == "managed_publishing" and release["platform"] != "android":
            raise ValueError("公開の管理はGoogle Playの版に記録します。")
        if item == "listing_text" and not store_state_inputs(release, None)["listing_text"]:
            raise ValueError("掲載文の読み戻しは、版に掲載文のフォルダ（metadata）を登録してから記録してください。"
                             "照合した手元の掲載文がないと、あとで掲載文を変えても記録が古くなったと分かりません。")
        app_scope, release_scope = store_state_scopes(target, release)
        scope = app_scope if storestate.OWN_ITEMS[item][1] == "app" else release_scope
        storestate.save(db, release, scope, item, value, source, note,
                        store_state_inputs(release, None).get(item, ""), now())
    return {"recorded": {"item": item, "value": value}, "store_states": store_state_report(db, target, release),
            "rule": "画面から読み戻した記録です。承認・送信・公開の代わりにはなりません。"}


# How long a reading of the account and the agreements stands in for the person's own confirmation of a version.
# Launch Tower's own choice, not a store rule: an agreement can lapse or need renewal, so an old reading is asked again.
ACCOUNT_READING_DAYS = 30


def account_reading_current(entry, target, release, *, app_page=False):
    """True when a saved account or agreements reading was taken after this version was registered, within
    ACCOUNT_READING_DAYS, and, for the account, on the target app's own console page."""
    try:
        observed = datetime.fromisoformat(entry["observed_at"])
    except (KeyError, TypeError, ValueError):
        return False
    if entry.get("unavailable_since") or datetime.now(timezone.utc) - observed > timedelta(days=ACCOUNT_READING_DAYS):
        return False
    registered = release.get("registered_at")
    if registered and observed < datetime.fromisoformat(registered):
        return False
    if app_page:
        try:
            console_source(entry.get("source") or "", target, app_required=True)
        except ValueError:
            return False
    return True


def observed_intake(release, target, conditions):
    report = checklist(release, target)
    account = conditions.get("account", {}).get("value")
    agreements = conditions.get("agreements", {}).get("value")
    value = (account if account in {"sign_in", "identity"} else "agreement" if agreements == "action_required" else
             "ready" if account == "ready" and agreements == "active" else None)
    if value:
        field = next(item for item in report["fields"] if item["key"] == "account_setup")
        field.update(value=value, state="observed")
    return report


def published_record(db, release, scope=None):
    """公開をストアで確かめて記録した版かどうか。"""
    row = db.execute("SELECT state,data FROM evidence WHERE release=? AND name='published_record'",
                     (release["id"],)).fetchone()
    if row:
        # 登録先のアプリを差し替えた場合は、前のアプリの公開を引き継がない。
        recorded = json.loads(row["data"]).get("target")
        return row["state"] == "pass" and (not scope or not recorded or recorded == scope)
    # この行を持たない以前の記録は、公開確認の記録から判断する。
    return bool(db.execute("SELECT 1 FROM evidence WHERE release=? AND name='publication' AND state='pass'",
                           (release["id"],)).fetchone())


def attach_workflow(db, target, release, state, keys=None):
    readbacks = saved_readbacks(db, target, release)
    edit = history(db, release, "play-edit") if release["platform"] == "android" else []
    artifact = next((item for item in state["checks"] if item["name"] == "artifact"), {})
    if artifact.get("state") in ("pending", "blocked") and (note := build_failure_note(db, release)):
        # A build that failed again in this run replaces what the one before it said.
        artifact["message"] = artifact["message"].partition("\n前回のビルド（")[0] + "\n" + note
    edit_current = bool(keys and edit and edit[0]["digest"] == fingerprint([target, keys, artifact.get("sha256")]))
    conditions = saved_conditions(db, target, release)
    account_condition = conditions.get("account", {}).get("value")
    agreement_condition = conditions.get("agreements", {}).get("value")
    account_check = next((item for item in state["checks"] if item["name"] == "account"), None)
    if (account_check and account_check["state"] == "pending" and account_condition == "ready" and agreement_condition == "active"
            and account_reading_current(conditions["account"], target, release, app_page=True)
            and account_reading_current(conditions["agreements"], target, release)):
        account_check.update(state="pass", message="対象アプリに紐づくアカウントと契約を、この版の登録後に管理画面で確認済みです。",
                             observed_at=min(conditions["account"]["observed_at"], conditions["agreements"]["observed_at"]))
    if account_condition in {"sign_in", "identity", "restricted"} or agreement_condition == "action_required":
        state["checks"].append(finding("account_setup", "blocked", "管理画面で認証、本人確認または規約・契約への対応が必要です。"))
    declarations = conditions.get("declarations", {}).get("fields", {})
    incomplete = [field for field, entry in declarations.items() if entry["value"] in {"pending", "draft"}]
    if release["track"] != "internal" and "child_law_attestation" in incomplete:
        state["checks"].append(finding("child_law_attestation", "blocked",
                                         "管理画面で児童関連法令の準拠保証が未確定です。"))
        incomplete.remove("child_law_attestation")
    if incomplete and release["track"] != "internal":
        state["checks"].append(finding("store_declarations", "blocked", "管理画面で未確定の申告があります。" + "、".join(incomplete)))
    store_regions = conditions.get("regions", {})
    included = sorted(set(release.get("region_excludes") or []) & set(store_regions["value"])) \
        if isinstance(store_regions.get("value"), list) else []
    if included:
        state["checks"].append(finding("store_regions", "blocked", f"配信から外す予定の国がストアで選ばれています: {', '.join(included)}。",
                                       missing=[], unexpected=included, **store_regions))
    elif release["track"] != "internal" and release.get("regions") and isinstance(store_regions.get("value"), list):
        planned, saved = set(release["regions"]), set(store_regions["value"])
        if planned != saved:
            missing, unexpected = sorted(planned - saved), sorted(saved - planned)
            state["checks"].append(finding("store_regions", "blocked",
                f"予定とストアの配信地域が異なります。未設定: {', '.join(missing) or 'なし'}／予定外: {', '.join(unexpected) or 'なし'}。",
                missing=missing, unexpected=unexpected, **store_regions))
    if "tester_plan" in target and testing_scope(target, release) is not None:
        plan, ready = target["tester_plan"], target.get("tester_emails", "pending")
        # テスター一覧を画面で読み戻して「割り当て済み」と記録した版には、アドレス待ちを出さない（方針が未定なら出す）。
        assigned = storestate.complete(store_state_report(db, target, release), "tester_list")
        if plan == "pending" or ready != "ready" and not assigned:
            state["checks"].append(finding(
                "testers", "blocked" if plan == "pending" else "pending",
                "テスターが未定です（方針: " + {"self": "A 自分のアカウントだけ", "others": "B 知人・協力者も加える"}.get(plan, "未定") + "）。"
                if plan == "pending" else "テスターのメールアドレスがまだ集まっていません。ストア画面に入力する直前に本人から受け取ります（保存しません）。",
                # iOSの製品版はTestFlightの工程も持つが、テスターがいなくても審査には提出できる。
                **({"category": "decision"} if release["track"] == "production" else {})))
    restriction = account_restriction(release, target)
    if restriction and restriction["state"] != "ok":
        state["checks"].append(finding("play_account", restriction["state"] if restriction["state"] == "blocked" else "pending",
                                       restriction["message"], restricted=[row["code"] for row in restriction["restricted"]],
                                       source_url=restriction.get("source_url", "")))
    if release["track"] == "production" and "contact_public" in target:
        chosen = contacts.decision(target)
        if chosen["public"] == "pending" or chosen["private"] == "pending":
            stops = [f"{row['title']}（{row['needed_before']}）" for row in contacts.summary(target)["kinds"]
                     if row["policy"] == "pending" and (row["key"].startswith("play_") and release["platform"] == "android"
                                                      or row["key"].startswith("apple_") and release["platform"] != "android")]
            state["checks"].append(finding(
                "contacts", "blocked", "連絡先メールが未定です。次の画面で止まります: " + "、".join(stops) + "。"
                "使うアドレスの種類を決めてください（アドレス自体は保存しません）。"))
        elif chosen["ready"] != "ready":
            state["checks"].append(finding(
                "contacts", "pending", "連絡先メールのアドレスがまだ作成済みではありません。" + contacts.WHEN_CREATE
                + "ストア画面に入力する直前に、アドレスをあなたから受け取ります（保存しません）。"))
    if release["track"] == "production":
        for item in state["checks"]:
            if item["name"] == "metadata" and item["state"] == "pass":
                item["weak_points"] = listing_copy.weak_points(
                    item.get("message"), "google" if target["platform"] == "android" else "apple", state["images"])
    if release["track"] == "production" and "listing_copy" in target:
        audited = any(item["name"] == "metadata" and item["state"] == "pass" for item in state["checks"])
        message = listing_copy.check_message(target, audited)
        if message:
            state["checks"].append(finding("listing_copy", message[0], message[1]))
    if release["track"] == "production" and target.get("public_pages_status", "live") != "live":
        undecided = target.get("public_pages", "later") == "later"
        published = pages.published_pages(profile_repo(db, release["id"]))
        state["checks"].append(finding(
            "public_pages", "blocked" if undecided else "pending",
            ("プライバシーポリシーとサポートページの置き場所が未定です。" if undecided else
             "プライバシーポリシーとサポートページがまだ公開されていません。") + "決める・公開する期限は " + pages.WHEN
            + (" " + pages.published_message(published) if published else "")))
    if release["platform"] == "android" and release["track"] == "production":
        access = conditions.get("production_access", {"value": "unknown"})
        if production_access_blocked(conditions):
            counts = [f"{STORE_CONDITIONS[key][0]}: {conditions[key]['value']}"
                      for key in ("opted_in_testers", "minimum_testers", "minimum_days")
                      if type(conditions.get(key, {}).get("value")) is int]
            suffix = f"（{'、'.join(counts)}）" if counts else ""
            state["checks"].append(finding("production_access", "blocked", "Play Consoleで製品版アクセスが未付与です。" + suffix, **access))
        elif release.get("first") is True and (access["value"] == "unknown" or access.get("unavailable_since")):
            state["checks"].append(finding("production_access", "pending",
                                            "初回配信の製品版アクセスをPlay Consoleの対象アプリで照合してください。", **access))
    if release["track"] == "production":
        tests = [state["testing"]] if "testing" in state else linked_test_statuses(db, target, release)
        issues = [f"{test['channel']} · {item['device']} · {item['operation']}"
                  for test in tests for item in latest_qa_issues(test) if item["severity"] in {"critical", "high"}]
        if issues:
            state["checks"].append(finding("test_regressions", "blocked", "対象ビルドの実機QAで観測した重大な問題\n" + "\n".join(issues),
                                           category="observed_failure"))
    state.update(readbacks=readbacks, store_conditions=conditions_report(release, conditions),
                 store_states=store_state_report(db, target, release),
                 intake=observed_intake(release, target, conditions), draft_settings={
        "play_staging": bool(target.get("play_staging")), "play_production": play_production(target, release),
        "managed_publishing": managed_publishing(db, target, release), "play_edit_state": (
            edit[0]["state"] if edit_current else "changed" if edit else None),
        "api_ready": auth_checks(target, release)[0]["outcome"] == "credential_present",
        "upload_ready": (target.get("issuer_id") and target.get("transporter_key_id") and
                         (artifact.get("format") in {".ipa", ".pkg"})),
        "listing_verified": bool(keys and (draft := saved_listing_draft(db, target, release, keys, state.get("images", []))) is not None
                                 # Encryption that needs documents is declared on the store's own screen, not through `draft`.
                                 and not set(draft.get("required", ())) - {"export_compliance"}),
        "review_verified": bool(keys and any(row["digest"] == fingerprint([readback_scope(target), keys["storefront"]])
                                               and row["state"] == "verified" for row in history(db, release, "review-draft"))),
        "local_draft_prepared": bool(keys and any(row["digest"] == fingerprint([keys, "test" if release["track"] != "production" else "production"])
                                                   and row["state"] == "console_required" for row in history(db, release, "resume-local_draft"))),
    })
    state["checks"] = list({item["name"]: item for item in state["checks"]}.values())
    if found := saved_apple_results(db, target, release):
        state["apple_results"] = found
    state["rejection_fixed"] = bool(rejection_fix(db, target, release))
    state["published_record"] = published_record(db, release, readback_scope(target))
    state["workflow"] = workflows(release, state, readbacks)
    attach_requests(db, target, release, state)
    return state


def attach_requests(db, target, release, state):
    """Adds `ask` to the next step of each phase when the Mac app hands that step over (journey.ASKED): the text to paste
    into an AI assistant and the folder to open. Adds `question` when an answer settles the step (journey.DECIDED): what
    the app asks on its own screen. Both are part of the view and nothing is saved. autopilot is loaded only for a
    release that stands on such a step."""
    for trip in state["workflow"]["journey"].values():
        step = trip["next"]
        if step and step["code"] in ASKED:
            ledger = db.execute("PRAGMA database_list").fetchone()[2]
            found = autopilot.request(step, release, target, state.get("app") or release["app"], state.get("repo"),
                                      Path(ledger).parent if ledger else None)
            if found:
                step["ask"] = found
        elif step and step["code"] in DECIDED:
            found = autopilot.question(step, fetch(db, "profiles", release["app"]), release)
            if found:
                step["question"] = found


def incomplete_snapshot(db, target, release, message):
    state = {"checks": [finding("source", "not_checked", message)], "regions": release.get("regions", []),
             "can_run_qa": False, **testing_section(db, target, release)}
    return attach_workflow(db, target, release, state)


def update_basis(release, source, artifact):
    metadata = release.get("metadata")
    pack = release.get("pack")
    return {"source": source, "artifact": artifact.get("sha256"),
            "listing": [tree_digest(Path(path)) if path and Path(path).is_dir() else None for path in (metadata, pack)]}


def apple_size_classes(platform, images):
    """A report beside the screenshots check: which Apple device size each accepted image can be treated as. It never
    changes the check's state or message."""
    rows = size_report(images) if platform in APPLE_SCREENSHOT_PLATFORMS else []
    return {"size_classes": rows} if rows else {}


def required_sizes(target, release, images):
    """The sizes Apple's page names as required for the target's platform (iPhone and iPad for iOS, Mac for macOS),
    judged from each image's pixel size (screenshot_sizes.required_gaps). Empty for a platform Apple's page does not
    cover and while no image was accepted: an unregistered pack stays not started."""
    if target["platform"] not in APPLE_SCREENSHOT_PLATFORMS or not images:
        return {}
    devices = prefill(release, target)[0].get("supported_devices")
    return required_gaps(images, default_locale=target["locales"][0], supported_devices=devices,
                         platform=target["platform"])


def import_capture(db, args):
    """`device-capture import`: the plan for putting the pictures a capture folder holds into the release's pack, or (with
    the plan's value) the import. The pack and the listing languages are the registered ones, not paths typed here. After
    an import, the pack's own size reports are shown as information; they do not decide whether the import happened."""
    release = fetch(db, "releases", args.id)
    target = fetch(db, "profiles", release["app"])["targets"][release["platform"]]
    result = device_import.run(args.id, release.get("pack"), target["platform"], target["locales"], target.get("slots", {}),
                               args.source, locale=args.locale, locale_map=args.locale_map, slot=args.slot, pick=args.pick,
                               reviewed=args.reviewed, replace_stale=args.replace_stale)
    images = result.pop("images", None)
    if images is not None:
        result.update(apple_size_classes(target["platform"], images))
        required = required_sizes(target, release, images)
        if required:
            result["required_sizes"] = required
    return result


def repo_reads(memo, repo):
    """git_source and declaration_source of one repository, read once per view (a list reads several releases of the
    same app). Without a memo every call reads the repository again."""
    if memo is None:
        return git_source(repo), declaration_source(repo)
    cached = memo.setdefault("repos", {})
    if repo not in cached:
        cached[repo] = (git_source(repo), declaration_source(repo))
    return cached[repo]


def snapshot(db, profile, release, *, rules=None, memo=None):
    """The state of one release. `memo` is for views only (list, status): it lets the view reuse one reading of a
    repository and a recorded full verification of an unchanged artifact. Gating commands pass none."""
    target = profile["targets"][release["platform"]]
    images, problems = inspect_images(release.get("pack"), target["platform"], target["locales"],
                                      target["locales"][0], target.get("slots", {}))
    required = required_sizes(target, release, images)
    problems = problems + required.get("gaps", [])
    notes = required.get("warnings", []) + required.get("unverified", [])
    artifact = artifact_status(target, release, db, memo)
    source, declared = repo_reads(memo, Path(profile["repo"]))
    rules = rule_digests() if rules is None else rules
    keys, legacy = context_keys(profile, target, release, source, images, artifact, declared=declared, rules=rules)
    # 指摘ごとの判定は、その指摘（名前に含む）と、署名済み成果物と、確認リストの入力に結びつける。
    # ソース監査の入力（アプリ全体のツリーと検査ルール）は入れない。監査をやり直して同じ指摘が出れば、判定はそのまま使える。
    keys["finding_review"] = fingerprint([keys["checklist"], artifact.get("sha256")])
    legacy["finding_review"] = fingerprint([keys["source"], legacy["checklist"], artifact.get("sha256")])
    # 素材パックが未登録なのは未着手。登録した内容の不備だけを要対応にする。
    composed = composer.composed_report(release.get("pack"))
    notes = notes + composer.composed_lines(composed)
    # tiger_screen_shot が書いた各画像の文字（osg.texts）。強い表現は止め、翻訳漏れなどは確かめる点として添える。
    texts = osg_texts.osg_report(release.get("pack"), target["platform"])
    text_stops, text_notes = osg_texts.osg_lines(texts)
    if problems != [EMPTY_PACK]:
        problems = problems + text_stops
    notes = notes + text_notes
    shots = ("pending" if not release.get("pack") or problems == [EMPTY_PACK] else "blocked" if problems
             else "stale" if composed.get("stale") else "pass")
    stages = [finding("screenshots", shots,
                      "\n".join(problems + notes) if problems else
                      "\n".join([f"{len(images)} 枚の掲載画像を照合しました。", *notes]),
                      **apple_size_classes(target["platform"], images),
                      **({"required_sizes": required} if required else {}),
                      **({"composed": composed} if composed else {}),
                      **({"osg_texts": texts} if texts else {})), artifact]
    if target.get("preflight"):
        stages.append(observe(db, release, "build_preflight", keys["build_preflight"],
                              "アプリの配布設定を検査してください。"))
    terms_set = (registration_matches(release, target)
                 and (release.get("regions") or release.get("region_scope") == WORLDWIDE) and isinstance(release.get("price"), str)
                 and release["price"].strip() and release.get("publication")
                 and type(release.get("purchases")) is bool and type(release.get("first")) is bool)
    if terms_set and release.get("region_scope") == WORLDWIDE and not release.get("regions"):
        # 予定は「全世界（除外を引く）」で決まっている。ストアが実際に選んでいる国は、読み戻しと送信直前の照合で確かめる。
        conditions = ("配信条件を登録しました。全世界配信の予定です" + (f"（除外: {', '.join(release['region_excludes'])}）"
                      if release.get("region_excludes") else "") + "。公式ストアで選ばれている国は、"
                      + ("送信の直前にApp Store Connectから読み戻し、確認票に出します。" if release["platform"] != "android" else
                         "Play Consoleで設定したあとに record-store-conditions で読み戻して照合します。"))
    elif terms_set:
        conditions = "配信条件を登録しました。"
    else:
        conditions = "価格・地域・支援購入・公開方式・初回扱いを確定してください。"
    stages.append(finding("conditions", "pass" if terms_set else "pending", conditions))
    report = checklist(release, target)
    if release["track"] == "production":
        # 確認リストを保存する前でも、申告の未回答は指摘する。価格や地域は、上の配信条件が指摘する。
        pending = unanswered(report, (*BASE, *DECLARATIONS, "supported_devices") if report["saved_at"] else DECLARATIONS)
        if pending:
            stages.append(finding("intake_production", "pending", "開始時の確認リストで確認する項目\n" + "、".join(pending),
                                  category="decision"))
    source_check = observe(db, release, "source", keys["source"], "ソース監査を実行してください。")
    if source_check["state"] in {"pass", "blocked"} and "findings" in source_check:
        for item in source_check["findings"]:
            if not {"id", "severity", "title", "file", "fix"} <= item.keys():
                continue
            item["finding_key"] = fingerprint({name: item[name] for name in ("id", "severity", "title", "file", "fix")})
            carry_forward(db, release, "finding-" + item["finding_key"], keys["finding_review"], legacy["finding_review"])
            decision = observe(db, release, "finding-" + item["finding_key"], keys["finding_review"], "")
            if decision["state"] == "stale" and "resolution" not in item:
                item["review_stale"] = True
            if decision["state"] == "reviewed":
                if decision["decision"]["outcome"] == "confirmed_issue":
                    item["confirmed_issue"] = decision["decision"]
                    if "resolution" in item:
                        item["automated_resolution"] = item.pop("resolution")
                elif "resolution" not in item:
                    item["resolution"] = decision["decision"]
        if source_check.get("audit_complete"):
            source_check["state"] = "blocked" if any(
                item["severity"] in {"critical", "high"} and "resolution" not in item for item in source_check["findings"]
            ) else "pass"
        unresolved = dict.fromkeys(("critical", "high", "medium"), 0)
        resolved = 0
        for item in source_check["findings"]:
            if "resolution" in item:
                resolved += 1
            else:
                unresolved[item["severity"]] += 1
        source_check["finding_counts"] = {"unresolved": unresolved, "resolved": resolved}
    stages.append(source_check)
    for name, prompt in {"metadata": "掲載原稿を登録して監査してください。", **MANUAL}.items():
        if name in CARRIED:
            # 変える前の入力には検査ルールが入っていた。一致したなら、記録の時のルールは今のルールと同じ。
            carry_forward(db, release, name, keys[name], legacy[name], **({"rules": rules} if name == "checklist" else {}))
        check = observe(db, release, name, keys[name], prompt)
        if name == "checklist":
            rules_update(check, rules)
        stages.append(check)
    if db.execute("SELECT 1 FROM evidence WHERE release=? AND name='publication'", (release["id"],)).fetchone():
        stages.append(observe(db, release, "publication", keys["publication"], "公開状況を再確認してください。"))
    has_qa = db.execute("SELECT 1 FROM evidence WHERE release=? AND name='qa'", (release["id"],)).fetchone()
    if target.get("qa_command") or has_qa or target.get("qa_required"):
        qa = observe(db, release, "qa", keys["qa"], "対象成果物で登録済みQAを実行してください。")
        latest = db.execute("SELECT name FROM evidence WHERE release=? AND digest=? AND name IN ('qa','qa-attempt') "
                            "ORDER BY rowid DESC LIMIT 1", (release["id"], keys["qa"])).fetchone()
        if latest and latest["name"] == "qa-attempt" and qa["state"] != "blocked":
            qa.update({key: value for key, value in observe(db, release, "qa-attempt", keys["qa"], "").items() if key != "name"})
        # Only a recorded test result can establish a failure; an exit code alone cannot.
        qa["category"] = ("observed_failure" if qa["state"] == "blocked" else
                          "required" if target.get("qa_required", bool(target.get("qa_command"))) else
                          "unverified_risk" if qa["state"] == "not_checked" else "additional_qa")
        stages.append(qa)
    if release.get("update"):
        stages.append(updating.readiness(db, profile["repo"], target, release,
                                         update_basis(release, source, artifact), images))
    store, console = STORES[target["platform"]]

    publication = next((item for item in stages if item["name"] == "publication"), None)
    blocked = next((item["message"] for item in stages if item["state"] != "pass"), None)
    if publication and publication["state"] == "pass":
        blocked = "予定地域で対象版の公開を確認しました。"
    state = {"id": release["id"], "app": profile["name"], "platform": target["platform"], "store": store,
            "console": console, "bundle": target["bundle"], "store_id": target.get("store_id"),
            "repo": profile["repo"], "version": release["version"], "build": release["build"], "track": release["track"],
            "regions": release.get("regions", []), "images": images, "checks": stages, "operations": operation_statuses(db, release),
            "can_run_qa": bool(target.get("qa_command")),
            "next": blocked or "対象版のストア状態を照会してください。",
            **testing_section(db, target, release)}
    return attach_workflow(db, target, release, state, keys), keys


def expand(argv, release):
    values = {key: release.get(key) or "" for key in ("version", "build", "artifact", "pack")}
    return [re.sub(r"\{(version|build|artifact|pack)\}", lambda match: values[match[1]], arg) for arg in argv]


def privacy_corrections(repo, target, artifact):
    if target["platform"] != "ios" or artifact["state"] != "pass" or artifact.get("format") != ".ipa":
        return {}
    root = Path(repo).resolve()
    packaged = artifact.get("privacy_manifests", {})
    corrections = {}
    for raw, resource in target.get("privacy_manifest_sources", {}).items():
        source = root / raw
        if not source.resolve().is_relative_to(root) or not packaged.get(resource):
            continue
        try:
            plist = plistlib.loads(source.read_bytes())
            if not isinstance(plist, dict) or plist.get("NSPrivacyAccessedAPITypes") != []:
                continue
            del plist["NSPrivacyAccessedAPITypes"]
            if manifest_digest(plist) == packaged[resource]:
                corrections[str(source)] = {"packaged_manifest": resource, "artifact_sha256": artifact["sha256"]}
        except (OSError, ValueError, TypeError):
            continue
    return corrections


def guard_details(report, code, platform, corrections=None):
    # Use the Fleet Sweep parser so deadlines and findings keep the same meaning in both workflows.
    import importlib.util
    spec = importlib.util.spec_from_file_location("storegate_fleet", ROOT / "scripts/fleet-sweep.py")
    fleet = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fleet)
    findings, summaries, coverages = fleet.parse_report(report)
    problem = fleet.integrity_problem(code, findings, summaries, coverages)
    if platform == "ios" and not problem and corrections:
        for item in findings:
            file, marker, _ = item["title"].partition(": NSPrivacyAccessedAPITypes is an empty array.")
            if marker and item["id"] == "APPLE-MANIFEST-API-TYPES-EMPTY" and file in corrections:
                item["resolution"] = corrections[file]
    coverage = False
    if not problem:
        state, ios, android, _web, macos, _reason = coverages[0]
        coverage = state == "complete" and {"ios": ios, "android": android, "macos": macos}[platform] == "1"
    if any(item["severity"] in {"critical", "high"} and "resolution" not in item for item in findings):
        return "blocked", findings, coverage
    return "pass" if coverage else "not_checked", findings, coverage


def guard_result(report, code, platform, corrections=None):
    return guard_details(report, code, platform, corrections)[:2]


def review_finding(db, profile, release, args):
    state, keys = snapshot(db, profile, release)
    checks = {item["name"]: item for item in state["checks"]}
    source = checks["source"]
    if checks["artifact"]["state"] != "pass" or not source.get("audit_complete"):
        raise ValueError("対象成果物の署名と、対象ストアを網羅した最新のソース監査を先に確認してください。")
    items = [item for item in source.get("findings", []) if item.get("finding_key") == args.finding]
    if len(items) != 1:
        raise ValueError("現在の監査から個別の指摘の確認値を指定してください。")
    note, evidence = args.note.strip(), args.evidence.strip()
    if not note or not evidence:
        raise ValueError("指摘ごとの判断理由と、照合した根拠の参照先を入力してください。")
    privacy_text.refuse(note, "判断理由")
    record(db, release, "finding-" + args.finding, keys["finding_review"], "reviewed", {"message": note, "decision": {
        "outcome": args.outcome, "note": note, "evidence": evidence, "artifact_sha256": checks["artifact"]["sha256"],
    }})
    return snapshot(db, profile, release)[0]


def audit(db, profile, release, folder=None):
    target = profile["targets"][release["platform"]]
    state, keys = snapshot(db, profile, release)
    artifact = next(item for item in state["checks"] if item["name"] == "artifact")
    if target.get("preflight"):
        audit_build_preflight(db, profile, release, target, keys["build_preflight"], folder)
    audit_source(db, profile, release, target, artifact, keys["source"])
    if release.get("metadata"):
        audit_metadata(db, release, target, keys["metadata"])


def audit_build_preflight(db, profile, release, target, key, folder=None):
    try:
        check_only = {key: target.get(key) for key in ("build_method", "preflight")}
        if problems := build_tool_problems(check_only, profile["repo"]):
            raise ValueError("\n".join([*problems, TOOL_NEXT]))
        environment = resolve_jdk(target).environment() if target["platform"] == "android" else None
        argv = expand(target["preflight"], release)
        result = run(argv, profile["repo"], env=environment, merge=True)
        message = ("アプリの配布設定を検査しました。" if not result.returncode else
                   "アプリの配布設定を確認してください。登録された事前検査が通っていません。")
        outcome = "blocked" if result.returncode else "pass"
        if folder is not None:
            log = build_log(folder, release, profile["repo"], [argv], environment)
            log.add("ビルド前検査", argv, result.returncode, result.stdout)
            if result.returncode:
                message = "\n".join([message, "出力の末尾:", *("  " + row for row in log.excerpt), f"ログ: {log.path}"])
    except ValueError as exc:
        outcome, message = "blocked", str(exc)
    except subprocess.TimeoutExpired as exc:
        outcome, message = "blocked", "登録された事前検査が時間内に終わりませんでした。コマンドと実行環境を確認してください。"
        if folder is not None:
            log = build_log(folder, release, profile["repo"], [exc.cmd if isinstance(exc.cmd, list) else []], None)
            log.add("ビルド前検査", exc.cmd if isinstance(exc.cmd, list) else [], None, exc.output)
            message += f"\nログ: {log.path}"
    except OSError as exc:
        # The command could not be started (permission, a broken interpreter line...): recorded, never a crash.
        outcome = "blocked"
        message = f"登録された事前検査を実行できません（{exc.strerror or type(exc).__name__}）。コマンドと実行権限を確認してください。"
    record(db, release, "build_preflight", key, outcome, {"message": message})

def audit_source(db, profile, release, target, artifact, key):
    command = ["bash", str(ROOT / "agent-os/hooks/launchtower-guard.sh"), profile["repo"], "--platform", release["platform"]]
    sdk_evidence = {}
    if target["platform"] == "android" and artifact["state"] == "pass" and artifact.get("format") == ".aab":
        command.extend(["--android-artifact-sdk", str(int(artifact["sdk"]))])
        sdk_evidence["android_target"] = {"sdk": artifact["sdk"], "artifact_sha256": artifact["sha256"]}
    env = dict(os.environ)
    env.pop("APP_STORE_GUARD_OK", None)
    # The release record reviews every finding itself (review-finding), so a guard waiver never hides one here.
    for name in envnames.both("LAUNCHTOWER_WAIVERS"):
        env.pop(name, None)
    guard = run(command, timeout=180, env=env)
    lines = [line for line in guard.stdout.decode(errors="replace").strip().splitlines() if line]
    # The standalone guard is advisory and can return zero with incomplete evidence.
    text = "\n".join(lines)
    corrections = privacy_corrections(profile["repo"], target, artifact)
    result, findings, complete = guard_details(text, guard.returncode, release["platform"], corrections)
    resolved_count = sum("resolution" in item for item in findings)
    if resolved_count:
        text = f"署名済みIPAでPrivacy Manifestの修正を {resolved_count} 件確認しました。\n" + text
    if sdk_evidence:
        text = f"署名済みAABの対象SDKはAPI {artifact['sdk']}です。Gradleの静的検査結果も記録しています。\n" + text
    record(db, release, "source", key, result,
           {"message": text or "ガードの実行結果を確認してください。", "findings": findings, "audit_complete": complete, **sdk_evidence})


def review_notes_required(target, release):
    """A first Apple production submission is audited with its App Review notes; changing `first` changes the audit."""
    return target["platform"] != "android" and release["track"] == "production" and release.get("first") is True


def audit_metadata(db, release, target, key):
    cmd = [sys.executable, str(ROOT / "scripts/metadata-audit.py"), release["metadata"],
           "--platform", "google" if target["platform"] == "android" else "apple", "--check-urls", "--release-check"]
    if review_notes_required(target, release):
        cmd.append("--require-review-notes")
    meta = run(cmd, timeout=240)
    state = {0: "pass", 2: "blocked"}.get(meta.returncode, "not_checked")
    record(db, release, "metadata", key, state,
           {"message": meta.stdout.decode(errors="replace").strip() or "掲載原稿の監査結果を確認してください。"})


def build(db, profile, release, folder):
    target = profile["targets"][release["platform"]]
    repo = Path(profile["repo"])
    if problems := build_tool_problems(target, repo):
        raise BuildStopped("tool_missing", "\n".join(problems) + "\nビルドは始めていません。", TOOL_NEXT, wait="decision")
    inputs = build_inputs(target, release, repo)
    if inputs["state"] != "pass":
        raise ValueError(inputs["message"])
    commands = build_commands(profile, target)
    signing = signing_inputs(target)
    if signing["state"] != "pass":
        raise ValueError(signing["message"])
    environment = resolve_jdk(target).environment() if target["platform"] == "android" else None
    pattern = release.get("artifact_pattern")
    artifact = release.get("artifact")
    if not pattern and not artifact:
        raise ValueError("受け取る署名成果物のパスを配信設定に登録してください。")
    def candidates():
        paths = glob.glob(pattern) if pattern else [artifact]
        return {str(path): path.stat().st_mtime_ns for path in map(Path, paths) if path.exists()}

    with build_host(repo, build_outputs(target, release)):
        log = build_log(folder, release, repo, [*commands, target.get("preflight") or []], environment)
        try:
            if target.get("preflight"):
                run_logged(log, "ビルド前検査", expand(target["preflight"], release), repo, 120, environment,
                           "preflight_failed", "アプリの配布設定が未完了です。登録されたビルド前検査が終了コード {code} を返しました。")
            previous = candidates()
            for argv in commands:
                run_logged(log, "ビルド", expand(argv, release), repo, 7200, environment,
                           "build_failed", "ビルドが終了コード {code} を返しました。")
            changed = [path for path, modified in candidates().items() if previous.get(path) != modified]
            if len(changed) != 1:
                raise BuildStopped("artifact_unidentified", "今回生成した成果物を一意に特定できません。",
                                   "登録した出力パスを確認してください。", wait="decision", log=log.path)
            release["artifact"] = changed[0]
            result = artifact_status(target, release)
            if result["state"] != "pass":
                raise BuildStopped("artifact_refused", result["message"], "成果物と登録内容を確認してください。",
                                   wait="decision", log=log.path)
        except BuildStopped as exc:
            record_build(db, release, "failed", exc.info)
            raise
        save_config(db, "releases", release)
        record_build(db, release, "verified", {"log": str(log.path)} if log.path else {})
    state, _ = snapshot(db, profile, release)
    return state


def transporter_problem(target):
    """What stops iTMSTransporter before it sends anything, found before the attempt is recorded."""
    if not shutil.which("xcrun"):
        return "xcrun が見つかりません。Xcodeのコマンドラインツールを入れてから upload-build を実行してください。"
    if not appleauth.transporter_key(target.get("transporter_key_id")):
        return (f"Transporterは AuthKey_{target.get('transporter_key_id')}.p8 を private_keys、~/private_keys、~/.private_keys、"
                "~/.appstoreconnect/private_keys のどれかからしか読みません（環境変数や LAUNCHTOWER_ASC_KEY_PATH は読みません）。"
                "鍵の置き場所を本人が決めてから実行してください。鍵の中身はチャットやリポジトリに貼らないでください。")
    return None


def build_log(folder, release, repo, argvs, environment):
    return BuildLog(folder, release, secret_values(repo, argvs, environment or dict(os.environ)))


def run_logged(log, title, argv, repo, timeout, environment, code, cause):
    """Run one registered command, keep its output in the log, and stop with what is known. The reason a command
    failed is not guessed: the end of its output and the log are what the person reads. A 1Password sign-in failure
    with a known message is the one cause that is named."""
    look = "出力の末尾とログを確認してください。原因は自動では特定できません（不明）。"
    try:
        result = run(argv, repo, timeout=timeout, env=environment, merge=True)
    except subprocess.TimeoutExpired as exc:
        log.add(title, argv, None, exc.output)
        raise BuildStopped("timeout", f"{title}が時間内（{timeout}秒）に完了せず、中断しました。", look,
                           excerpt=log.excerpt, log=log.path) from None
    except OSError as exc:
        log.add(title, argv, 127, f"{exc.strerror}: {exc.filename}".encode())
        raise BuildStopped("not_started", f"{title}のコマンドを起動できません。", look,
                           excerpt=log.excerpt, log=log.path) from None
    log.add(title, argv, result.returncode, result.stdout)
    if result.returncode:
        known = password_manager_signin(argv, result.stdout)
        if known:
            raise BuildStopped(code, f"{cause.format(code=result.returncode)}{known}", PASSWORD_MANAGER_NEXT,
                               wait="decision", excerpt=log.excerpt, log=log.path)
        if gaps := signing_gaps(result.stdout):
            raise BuildStopped(code, f"{cause.format(code=result.returncode)}{gaps[0]}", gaps[1],
                               wait="decision", excerpt=log.excerpt, log=log.path)
        raise BuildStopped(code, cause.format(code=result.returncode), look, excerpt=log.excerpt, log=log.path)


# Messages a 1Password step prints when it could not read the vault: the signing wrapper's own code and the
# 1Password CLI's "not signed in" wording. Only these are recognized; anything else stays "unknown".
PASSWORD_MANAGER_FAILURES = re.compile(rb"AUTH_CHECK_FAILED|account is not signed in|not currently signed in", re.I)
PASSWORD_MANAGER_NEXT = ("1Password アプリを開いてロックを解除（サインイン）してから、もう一度ビルドしてください。"
                         "続くときは `op whoami` でサインインの状態を確かめてください。")


def password_manager_signin(argv, output):
    """A cause to add when a command that goes through 1Password failed with a known sign-in message, or ""."""
    through = any(os.path.basename(str(part)) == "op" or "1password" in str(part).lower() for part in argv)
    output = output or b""
    if not PASSWORD_MANAGER_FAILURES.search(output) or not (through or b"1password" in output.lower()):
        return ""
    return "1Password の認証を確認できず、署名に使う値を読めませんでした。1Password のロック中かサインイン切れが考えられます。"


# xcodebuild's own wording when an export cannot sign for the store (read from Xcode 27 on 2026-12-18).
NO_PROFILES = re.compile(rb"No profiles for '([A-Za-z0-9.-]+)' were found")
NO_INSTALLER = b'No signing certificate "Mac Installer Distribution" found'
SIGNED_OUT = b"Your session has expired. Please log in."


def signing_gaps(output):
    """(what is missing, what the person does about it) when an export stopped at store signing, or None."""
    output = output or b""
    causes, steps = [], []
    bundles = sorted({match.decode() for match in NO_PROFILES.findall(output)})
    if bundles:
        causes.append(f"App Store配布用のプロファイルがありません（{'、'.join(bundles)}）")
        steps.append(f"Apple Developerに、Bundle ID（{'、'.join(bundles)}）とApp Store配布用プロファイルを用意する"
                     "（ビルドを送ったあとはBundle IDを変えられないので、作る前に本人に確かめる）")
    if NO_INSTALLER in output:
        causes.append("Mac App Store用のインストーラ証明書（Mac Installer Distribution）がありません")
        steps.append("XcodeのSettings → Apple Accounts → Manage Certificatesで、Mac Installer Distributionを作る")
    if not causes:
        return None
    if SIGNED_OUT in output:
        causes.append("XcodeのApple Accountのサインインが切れています")
        steps.insert(0, "XcodeのSettings → Apple Accountsでサインインし直す")
    return f"{autopilot.UNSIGNED}。" + "。".join(causes) + "。", "。".join(steps) + "。終わったら同じ go をやり直すと、続きから進みます。"


def record_build(db, release, state, data):
    save_operation(db, release, "build", fingerprint([release["id"]]), state, data)


def build_failure_note(db, release):
    """What the last local build attempt said, for the artifact check, while there is still no good artifact."""
    last = history(db, release, "build")
    if not last or last[0]["state"] != "failed":
        return ""
    data = json.loads(last[0]["data"])
    when = datetime.fromisoformat(last[0]["time"]).astimezone().strftime("%Y-%m-%d %H:%M")
    lines = [f"前回のビルド（{when}）は失敗しました。{data.get('cause', '')}",
             *("  " + row for row in data.get("excerpt", [])[-3:])]
    if data.get("log"):
        lines.append(f"ログ: {data['log']}")
    return "\n".join(lines)


def list_releases(db, folder=None):
    registered = []
    rules = None
    memo = {}
    for row in db.execute("SELECT data FROM releases WHERE COALESCE(json_extract(data,'$.archived'),0)=0 ORDER BY id").fetchall():
        release = json.loads(row["data"])
        profile = None
        try:
            if rules is None:
                rules = rule_digests()
            profile = fetch(db, "profiles", release["app"])
            state, _ = snapshot(db, profile, release, rules=rules, memo=memo)
            target = profile["targets"][release["platform"]]
            state["start_checks"] = (auth_checks(target, release)
                                     + capacity_checks(folder or workspace(), profile["repo"], target, release)
                                     + build_readiness(target, release, profile["repo"], host=False))
        except (ValueError, KeyError, OSError, subprocess.TimeoutExpired) as exc:
            # 保存した版はそのまま広げない。保存形の `intake` などは画面が読む形と違い、1件でも混じると
            # アプリは一覧全体を読めず、登録したアプリが消えたように見える。
            state = {"id": release["id"], "app": (profile or {}).get("name", release["app"]),
                     **{key: release.get(key) for key in ("platform", "version", "build", "track")},
                     "regions": release.get("regions", []), "next": str(exc), "checks": [], "images": []}
            target = profile["targets"].get(release["platform"]) if profile else None
            if target:
                state.update(incomplete_snapshot(db, target, release, str(exc)))
                state["console"] = STORES[release["platform"]][1]
        registered.append(state)
    legacy = []
    for row in db.execute("SELECT id,data FROM legacy_mac ORDER BY id"):
        item = json.loads(row["data"])
        scope = item.get("scope", {})
        legacy.append({"id": row["id"], "app": item["name"], "platform": "macos",
                       "version": scope.get("version", ""), "build": scope.get("build", ""),
                       "phase": item.get("phase", "upload"), "history_count": len(item.get("records", []))})
    return {"releases": registered, "legacy": legacy}


class Blocked(ValueError):
    def __init__(self, message, result):
        super().__init__(message)
        self.result = result


def require_ready(state, excluded=()):
    open_checks = [item for item in state["checks"] if item["state"] != "pass" and item["name"] not in excluded
                   and item.get("category") not in NON_GATING]
    if open_checks:
        raise Blocked("対象版の必須項目が残っています。", state)


def history(db, release, action):
    return list(db.execute("SELECT * FROM operations WHERE release=? AND action=? ORDER BY time DESC",
                           (release["id"], action)))


def operation_statuses(db, release):
    operations = []
    for row in db.execute("SELECT action,state,time,data FROM operations WHERE release=? ORDER BY time DESC", (release["id"],)):
        entry = {name: row[name] for name in ("action", "state", "time")}
        if row["action"] == "store-status":
            entry["remoteState"] = json.loads(row["data"]).get("state")
        operations.append(entry)
    return operations


def discard_play_edits(db, release, adapter, keep=None):
    """Throw away every uncommitted Play edit the ledger holds for the release except `keep` (a digest).
    These are staged only and were never committed, so this never touches what is published. Returns how many were thrown away."""
    gone = 0
    for row in history(db, release, "play-edit"):
        if row["digest"] == keep or row["state"] == "discarded":
            continue
        edit = json.loads(row["data"]).get("edit")
        if edit:
            adapter.discard_edit(edit)
        save_operation(db, release, "play-edit", row["digest"], "discarded", {"edit": edit} if edit else {})
        gone += 1
    return gone


def save_operation(db, release, action, digest, state, data):
    with db:
        db.execute("INSERT OR REPLACE INTO operations VALUES (?, ?, ?, ?, ?, ?)",
                   (release["id"], action, digest, state, encoded(data), now()))


def linked_test_statuses(db, target, release):
    if release["platform"] != "android" or release["track"] != "production":
        return []
    prefix = "/".join(release[name] for name in ("app", "platform", "version", "build")) + "/"
    rows = db.execute("SELECT data FROM releases WHERE substr(id,1,?)=? ORDER BY id", (len(prefix), prefix))
    tests = []
    for row in rows:
        sibling = json.loads(row["data"])
        if scope := testing_scope(target, sibling):
            tests.append(testing_status(db, target, sibling, scope))
    return tests


def review_sections(db, target, release, state, action, metadata_digest):
    sections = packet_sections(release, target, state, state["readbacks"], action, metadata_digest,
                               linked_test_statuses(db, target, release))
    if action == "submit" and (fix := rejection_fix(db, target, release)):
        sections.append(section("rejection_fix", "差し戻しへの対応", [
            ("指摘番号", "、".join(fix["guidelines"]) or "なし"), ("直した内容", fix["fixed"])]))
    return sections


OPEN_REQUEST = ("running", "unknown", "requested")


def returned_submission(db, target, release):
    """What identifies the return from review that the last store reading shows, or None when it shows none."""
    found = (saved_apple_results(db, target, release) or {}).get("review") or {}
    if found.get("stage") not in ("rejected", "withdrawn"):
        return None
    submission = found.get("submission") or {}
    return {"stage": found["stage"], "version_state": found.get("version_state"),
            "submission": submission.get("id"), "submitted_at": submission.get("submitted_at")}


def rejection_fix(db, target, release):
    """The recorded answer to the return from review that is open now, or None. Sending the version again uses it up, so a
    second rejection needs its own."""
    current = returned_submission(db, target, release)
    rows = history(db, release, "rejection-fix")
    if not current or not rows:
        return None
    sent = any(row["state"] in OPEN_REQUEST for row in history(db, release, "submit"))
    if rows[0]["state"] != "recorded" and not (rows[0]["state"] == "used" and sent):
        return None
    data = json.loads(rows[0]["data"])
    same = all(data["returned"][key] == current[key] for key in ("submission", "submitted_at"))
    return data if same else None


def turn_fix(db, release, before, after):
    """Move the newest recorded fix between `recorded` and `used`."""
    rows = history(db, release, "rejection-fix")
    if rows and rows[0]["state"] == before:
        save_operation(db, release, "rejection-fix", rows[0]["digest"], after, json.loads(rows[0]["data"]))


def open_guidelines(db, release):
    """The guideline numbers noted for this version since its last resubmission. A rebuilt version has its own ID, so the
    notes of every build of the same version count."""
    prefix = "/".join(release[name] for name in ("app", "platform", "version")) + "/"
    rows = list(db.execute("SELECT action,state,time,data FROM operations WHERE substr(release,1,?)=? AND action IN ('rejection-note','rejection-fix')",
                           (len(prefix), prefix)))
    sent = max((row["time"] for row in rows if row["action"] == "rejection-fix" and row["state"] == "used"), default="")
    return sorted({json.loads(row["data"])["guideline"] for row in rows if row["action"] == "rejection-note" and row["time"] > sent})


def record_rejection_fix(db, target, release, fixed):
    """Record what was changed after a rejection, which lets the drafts and the resubmission go on. It sends nothing: the
    resubmission still needs the person's approval of this version."""
    fixed = (fixed or "").strip()
    if not fixed or len(fixed) > 2000:
        raise ValueError("直した内容を2000文字以内で書いてください。")
    privacy_text.refuse(fixed, "直した内容")
    returned = returned_submission(db, target, release)
    if not returned:
        raise ValueError(f"この版の差し戻しを、最新のストア照会で確認できません。先に resume {release['id']} --phase production --store を実行してください。")
    guidelines = open_guidelines(db, release)
    if returned["stage"] == "rejected" and not guidelines:
        raise ValueError("先に、App Reviewのメッセージにある指摘番号を --guideline で記録してください。")
    for row in history(db, release, "submit"):
        if row["state"] in (*OPEN_REQUEST, "received"):
            save_operation(db, release, "submit", row["digest"], "closed_by_rejection", {
                **json.loads(row["data"]), "closed_by": returned["version_state"], "closed_at": now()})
    for row in history(db, release, "review-draft"):
        # The version has to be put back into the submission, even when the listing did not change.
        save_operation(db, release, "review-draft", row["digest"], "closed_by_rejection", {})
    save_operation(db, release, "rejection-fix", fingerprint([returned, guidelines, fixed, now()]), "recorded",
                   {"returned": returned, "guidelines": guidelines, "fixed": fixed, "recorded_at": now()})
    return {"state": "fix_recorded", "guidelines": guidelines, "fixed": fixed,
            "next": "下書きの保存と再提出の準備へ進めます（resume）。再提出は、この版の確認票を本人が承認してから行います。"}


def reconcile_requests(db, release, remote, reconciled):
    received = []
    for action in ("submit", "publish"):
        for previous in history(db, release, action):
            if previous["state"] not in {"running", "unknown", "requested"}:
                continue
            details = json.loads(previous["data"])
            if reconciled(action, details["before"], remote, release, details):
                save_operation(db, release, action, previous["digest"], "received", details)
                received.append(action)
    return received


PACK_FILES = ("review_information/notes.txt", "apple_declarations.json")


def pack_digest(release):
    """Hashes of the owner-written answers that are saved to the store, so an approval covers their exact text."""
    folder = release.get("metadata")
    if not folder:
        return None
    found = {name: digest(Path(folder) / name) for name in PACK_FILES if (Path(folder) / name).is_file()}
    return found or None


def skipped(item, reason):
    return {"item": item, "reason": reason}


NO_LISTING = "この版に掲載原稿フォルダ（metadata）が登録されていません。版の設定に metadata を指定して release をやり直してください。"


def apple_answers(release, target=None):
    """Apple's questionnaire answers for this release, and a reason for each one that cannot be given.
    apple_declarations.json in the listing folder wins. Without it they follow from the declarations asked in `start`."""
    from stores import DECLARATIONS_FILE, apple_declarations_from_pack
    folder = release.get("metadata")
    if folder and (Path(folder) / PACK_FILES[1]).is_file():
        return apple_declarations_from_pack(release), {}
    if target is None:
        reason = f"申告の回答 {DECLARATIONS_FILE} が掲載原稿フォルダにありません。年齢制限と暗号化はApp Store Connectで未設定のままです。"
        return {}, {"age_rating": reason, "export_compliance": reason}
    return apple_declarations({item["key"]: item["value"] for item in checklist(release, target)["fields"]})


def sync_apple_pack(adapter, release, target=None):
    """Save the review notes and declarations that the owner wrote into the listing folder.
    Whatever is not saved is named in `skipped` with the reason, so a quiet no-op cannot pass for done."""
    from stores import REVIEW_NOTES_FILE, review_notes_from_pack
    if not release.get("metadata"):
        return {"skipped": [skipped(name, NO_LISTING) for name in ("review_notes", "age_rating", "export_compliance")]}
    folder, done, left = Path(release["metadata"]), {}, []
    notes = folder / PACK_FILES[0]
    if notes.is_file() and notes.read_text().strip():
        done["review_notes"] = adapter.sync_review_notes(release, review_notes_from_pack(release))["state"]
    else:
        left.append(skipped("review_notes", f"審査メモの原稿 {REVIEW_NOTES_FILE} がないか、空です。書くと反映します。"))
    answers, reasons = apple_answers(release, target)
    if "ageRating" in answers:
        done["age_rating"] = adapter.sync_age_rating(release, answers["ageRating"])["state"]
    if "usesNonExemptEncryption" in answers:
        done["export_compliance"] = adapter.sync_build_encryption(release, answers["usesNonExemptEncryption"])["state"]
    left += [skipped(name, reason) for name, reason in reasons.items()]
    return {**done, **({"skipped": left} if left else {})}


PLAY_SIGNIN_STEPS = (
    "Play Console の App content > Sign-in details（以前の App access）で、制限がある旨を選び、手順を追加する。",
    "ユーザー名・パスワード・手順は、入力する直前に本人から受け取り、ブラウザで入力する。値はファイル・ログ・コミットに書かない。",
    "手順は英語で書く。登録できるのは最大5組。2段階認証や位置の制限を審査で避けられるアカウントにする。",
    "保存できたことだけを読み戻す。Playにはこの欄を書き込むAPIがないため、ここからは反映しません。",
)
PLAY_SIGNIN_SOURCE = "https://support.google.com/googleplay/android-developer/answer/15748846"


PLAY_CONTACT_SOURCE = "https://developers.google.com/android-publisher/api-ref/rest/v3/edits.details"
PLAY_SAFETY_SOURCE = "https://developers.google.com/android-publisher/api-ref/rest/v3/applications/dataSafety"


def play_contact():
    """The contact details for the Play listing, from the environment only, and a `skipped` entry per missing one.
    The values are never returned to the caller's output, stored or logged."""
    from stores import PLAY_CONTACT_ENV, StoreError, play_contact_from_env
    try:
        contact = play_contact_from_env()
    except StoreError as error:
        return {}, [skipped("play_contact", str(error))]
    names = {"contactEmail": "play_contact_email", "contactPhone": "play_contact_phone",
             "contactWebsite": "play_contact_website"}
    return contact, [skipped(names[field], f"{variable} が渡されていないため、Playの値はそのままです。"
                             "認証ランナーから渡すか、Play ConsoleのStore settingsで入力してください。")
                     for field, variable in PLAY_CONTACT_ENV.items() if field not in contact]


def play_listing_urls(release, target):
    """The public URLs a Play declaration screen asks for, read from the listing folder."""
    folder = release.get("metadata")

    def read(*parts):
        path = Path(folder).joinpath(*parts) if folder else None
        text = path.read_text().strip() if path and path.is_file() else ""
        return text if re.fullmatch(r"https://\S+", text) else ""

    privacy = [read(locale, "privacy_url.txt") for locale in target.get("locales", [])]
    return list(dict.fromkeys(url for url in privacy if url)), read("account_deletion_url.txt")


def review_access(release, target):
    """Whether review needs a sign-in, from the declaration asked in `start`: True, False, or None while undecided."""
    answer = {item["key"]: item["value"] for item in checklist(release, target)["fields"]}.get("app_access")
    return {"required": True, "na": False}.get(answer)


# What App Review needs on the draft. While one of these was not sent, the draft is not finished: it is offered again and
# the version is not added to a review submission, where it could no longer be filled in.
REQUIRED_DRAFT = ("review_contact", "review_signin", "age_rating", "export_compliance", "categories", "content_rights",
                  "version_terms", "copyright", "price")


def sync_apple_review(adapter, release, target):
    """Save the review contact and the review sign-in on the store draft, from the environment only.
    A value that was not handed over is named in `skipped` with the variables to set; no value is returned or stored."""
    from stores import REVIEW_CONTACT_ENV, REVIEW_SIGNIN_ENV, StoreError, review_contact_from_env, review_signin_from_env
    done, left = {}, []
    try:
        contact = review_contact_from_env()
    except StoreError as error:
        if adapter.review_details_present(release, REVIEW_CONTACT_ENV) is True:
            done["review_contact"] = "already_in_store"
        else:
            left.append(skipped("review_contact", f"{error} 変数: {'、'.join(REVIEW_CONTACT_ENV.values())}"))
    else:
        done["review_contact"] = adapter.sync_review_contact(release, contact)["state"]
    required = review_access(release, target)
    if required is None:
        left.append(skipped("review_signin", "審査にログインが要るか（申告の「審査での特別なアクセス」）が未定です。"))
    elif not required:
        done["review_signin"] = adapter.sync_review_signin(release, False)["state"]
    else:
        try:
            signin = review_signin_from_env()
        except StoreError as error:
            if adapter.review_details_present(release, REVIEW_SIGNIN_ENV, signin=True) is True:
                done["review_signin"] = "already_in_store"
            else:
                left.append(skipped("review_signin", f"{error} 変数: {'、'.join(REVIEW_SIGNIN_ENV.values())}"))
        else:
            saved = adapter.sync_review_signin(release, True, signin)
            done["review_signin"] = saved["state"]
            if "password" in saved:
                # The password is sent and never read back: say so instead of letting it look verified.
                done["review_signin_password"] = saved["password"]
    return {**done, **({"skipped": left} if left else {})}


APP_INFO_FILES = {"name": "name", "subtitle": "subtitle", "privacy_url": "privacyPolicyUrl"}
CONTENT_RIGHTS = {"owned": False, "na": False, "licensed": True}


def sync_apple_info(adapter, release, target):
    """Save what App Store Connect keeps on the app, not on the version: the name, subtitle and privacy policy URL of each
    listing language, the categories, and the third-party content answer. Whatever is not set is named in `skipped`."""
    if not release.get("metadata"):
        return {"skipped": [skipped(name, NO_LISTING) for name in ("app_info", "categories", "content_rights")]}
    done, left, texts = {}, [], {}
    for locale in target["locales"]:
        folder = Path(release["metadata"]) / locale
        found = {field: (folder / f"{name}.txt").read_text().strip() for name, field in APP_INFO_FILES.items()
                 if (folder / f"{name}.txt").is_file()}
        texts[locale] = {field: value for field, value in found.items() if value}
    if any(texts.values()):
        done["app_info"] = adapter.sync_app_info(release, {locale: fields for locale, fields in texts.items() if fields})["state"]
    empty = sorted(f"{locale}/{name}.txt" for locale, fields in texts.items() for name, field in APP_INFO_FILES.items()
                   if field not in fields)
    if empty:
        left.append(skipped("app_info", "原稿がないか、空です（書くと反映します）: " + "、".join(empty)))
    categories = target.get("categories")
    if categories:
        done["categories"] = adapter.sync_categories(release, *categories)["state"]
    else:
        left.append(skipped("categories", "カテゴリが未定です（主カテゴリは審査提出に必須）。`start` の「App Storeのカテゴリ」か、プロファイルの categories で決めます。"))
    answer = {item["key"]: item["value"] for item in checklist(release, target)["fields"]}.get("rights")
    if answer in CONTENT_RIGHTS:
        done["content_rights"] = adapter.sync_content_rights(release, CONTENT_RIGHTS[answer])["state"]
    else:
        left.append(skipped("content_rights", "申告の「掲載・配信するコンテンツの権利」が未定です。"))
    return {**done, **({"skipped": left} if left else {})}


FREE_BASE_TERRITORY = "USA"


def sync_apple_terms(adapter, release, target=None):
    """Set the release method, copyright and price on the store draft. An existing price is never changed.
    The copyright is the one written in apple_declarations.json, otherwise this year and the holder asked in `start`.
    Whatever is not set is named in `skipped` with the reason."""
    from stores import RELEASE_TYPES, apple_declarations_from_pack
    if not release.get("metadata"):
        return {"skipped": [skipped(name, NO_LISTING) for name in ("version_terms", "price")]}
    answers = apple_declarations_from_pack(release) if (Path(release["metadata"]) / PACK_FILES[1]).is_file() else {}
    holder = (target or {}).get("copyright_holder")
    if "copyright" not in answers and holder:
        answers["copyright"] = f"{datetime.now(timezone.utc).year} {holder}"
    done, left = {}, []
    if target is not None and "copyright" not in answers:
        left.append(skipped("copyright", "権利者名が未定です。`start` の「著作権表示の権利者名」で決めるか、apple_declarations.json の copyright に書きます。"))
    if release.get("publication") in RELEASE_TYPES:
        done["version_terms"] = adapter.sync_version_terms(release, answers.get("copyright"))["state"]
    else:
        left.append(skipped("version_terms", "公開方式（manual か automatic）が未定です。"))
    price = str(release.get("price") or "").strip()
    territory = answers.get("baseTerritory") or (target or {}).get("base_territory")
    if price.lower() == "free":
        # A free app has no price to convert, so the base territory only has to be one Apple has. It is used only when the
        # app has no price schedule yet.
        done["price"] = adapter.sync_free_price(release, territory or FREE_BASE_TERRITORY)["state"]
    elif price and territory:
        from stores import StoreError
        try:
            done["price"] = adapter.sync_paid_price(release, territory)["state"]
        except StoreError as error:
            if error.uncertain:
                raise
            left.append(skipped("price", str(error)))
    elif price:
        left.append(skipped("price", "基準の国が未定です。`start` の「基準の国」で決めるか、apple_declarations.json の baseTerritory に書きます。"))
    else:
        left.append(skipped("price", "価格が未定です。"))
    return {**done, **({"skipped": left} if left else {})}


REVIEW_STAGES = (("rejected", REVIEW_REJECTED), ("in_review", {"IN_REVIEW"}), ("waiting", REVIEW_WAIT),
                 ("approved", REVIEW_APPROVED), ("published", PUBLISHED), ("draft", SUBMISSION_READY))
REVIEW_NEXT = {
    "draft": "審査にはまだ送信されていません。",
    "waiting": "Appleの審査待ちです。対応は不要です。時間をおいて再確認してください。",
    "in_review": "審査中です。対応は不要です。",
    "approved": "承認されました。公開方法が手動なら、公開の承認(publish)が必要です。",
    "published": "公開されています。ストアページで版と配信地域を確認してください。",
    "rejected": "差し戻されました。理由はApp Store ConnectのResolution Centerとメールで確認し、"
                "record-rejection で指摘番号を記録すると、該当する修正案を表示します。直したら --fixed で内容を記録すると、再提出の準備へ進めます。",
    "unknown": "状態を判定できません。App Store Connectの公式画面で確認してください。",
}
GUIDELINE = re.compile(r"[0-9]+(?:\.[0-9]+)*(?:\([a-z0-9]+\))*")


def review_stage(state):
    return next((name for name, states in REVIEW_STAGES if state in states), "unknown")


def review_watch(db, release, adapter):
    """Read where App Review stands and report what changed since the last look. Safe to poll."""
    remote = adapter.status(release)
    if not remote.get("version_id"):
        return {"state": "registration_required", "changed": False, "next": REVIEW_NEXT["unknown"]}
    observed = {"version_state": remote["state"], "submission_state": adapter.review_submission_state(remote),
                "build": remote.get("build")}
    stage = review_stage(remote["state"])
    seen = history(db, release, "review-watch")
    key = fingerprint(observed)
    changed = not seen or seen[0]["digest"] != key
    previous = json.loads(seen[0]["data"]) if seen else None
    if changed:
        save_operation(db, release, "review-watch", key, "observed", {**observed, "stage": stage, "observed_at": now()})
    result = {"state": stage, "observed": observed, "changed": changed, "next": REVIEW_NEXT[stage],
              "previous": {name: previous.get(name) for name in ("version_state", "submission_state", "observed_at")}
              if previous else None}
    if stage == "rejected":
        result["rejection_notes"] = [{name: json.loads(row["data"]).get(name) for name in ("guideline", "note", "patterns")}
                                     for row in history(db, release, "rejection-note")]
    return result


def record_rejection(db, release, guideline, note=""):
    """Record the guideline App Review cited and list the repository's known fixes for it."""
    guideline = (guideline or "").strip()
    if not GUIDELINE.fullmatch(guideline):
        raise ValueError("指摘番号は 2.1 や 5.1.1 のような形式で入力してください。")
    note = (note or "").strip()
    if len(note) > 2000:
        raise ValueError("メモは2000文字以内にしてください。")
    privacy_text.refuse(note)
    patterns = json.loads((ROOT / "data/rejection-patterns.json").read_text())["patterns"]
    found = [{"id": item["id"], "title": item["title"], "severity": item["severity"], "fix": item["fix"]}
             for item in patterns if item.get("platform") in ("apple", "both") and (
                 item.get("guideline") == guideline or str(item.get("guideline", "")).startswith((guideline + ".", guideline + "(")))]
    save_operation(db, release, "rejection-note", fingerprint([guideline, note]), "recorded",
                   {"guideline": guideline, "note": note, "patterns": [item["id"] for item in found], "recorded_at": now()})
    return {"state": "recorded", "guideline": guideline, "patterns": found,
            "message": "" if found else "このリポジトリに該当するパターンはありません。Resolution Centerの文面に沿って対応してください。"}


def standing_approval(db, target, release, grant=None, revoke=False):
    """Show, grant or revoke the owner's standing approval. Granting needs the confirmation of the exact statement and
    terms shown, so it cannot be given without having been displayed for the current terms."""
    identifier = standing.setting_id(release)
    saved = saved_setting(db, identifier)
    if revoke:
        if saved:
            with db:
                db.execute("DELETE FROM settings WHERE id=?", (identifier,))
        return {"state": "revoked" if saved else "off", "app": release["app"], "platform": release["platform"]}
    problem = standing.cannot_grant(target, release)
    terms = standing.terms(target, release)
    confirmation = fingerprint([identifier, standing.STATEMENT, terms])
    if grant is not None:
        if problem:
            raise ValueError(problem)
        if grant != confirmation:
            raise ValueError("表示した文面と条件が、いまの内容と一致しません。表示し直して本人に確認してください。")
        saved = {"id": identifier, "terms": terms, "statement": list(standing.STATEMENT), "granted_at": now()}
        save_config(db, "settings", saved)
    current = bool(saved and saved["terms"] == terms and not problem)
    return {"state": "on" if current else "void" if saved else "off", "app": release["app"], "platform": release["platform"],
            "statement": list(standing.STATEMENT), "terms": {standing.TERMS[key]: value for key, value in terms.items()},
            **({"granted_at": saved["granted_at"]} if saved else {}),
            **({"problem": problem} if problem else {"confirmation": confirmation} if not current else {})}


def listing_draft_digest(target, keys, images):
    return fingerprint([readback_scope(target), keys["metadata"], images])


def saved_listing_draft(db, target, release, keys, images):
    """The record of the last `draft` that saved the current listing, or None. `required` names what it could not send."""
    digest_now = listing_draft_digest(target, keys, images)
    row = next((row for row in history(db, release, "listing-draft") if row["digest"] == digest_now), None)
    return json.loads(row["data"]) if row else None


def submit_with_saved_approval(folder, db, release):
    """Submit for review only when an approval saved earlier matches the current summary exactly, or when the owner's
    standing approval covers it. It never saves an approval itself and never publishes."""
    try:
        result = execute(folder, db, argparse.Namespace(command="submit", id=release["id"], use_approval=True,
                                                        save_approval=None, approve=None), already_locked=True)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        return {"check": "submit", "outcome": "unconfirmed",
                "message": str(exc) if isinstance(exc, ValueError) else "送信結果を確認できません。再送せず対象版のストア状態を照会してください。"}
    outcome = result.get("state", "unconfirmed")
    row = {"check": "submit", "outcome": outcome}
    if outcome in {"confirmation_required", "approval_changed"}:
        row.update(confirmation=result["confirmation"], changed_inputs=result.get("changed_inputs", []),
                   message="保存済みの承認がないか、承認後に内容が変わりました。確認票(approval-packet)で内容を見て、"
                           "同じ内容を --save-approval で承認すると送信できます。")
        if reasons := result.get("standing_refused"):
            row["standing_refused"] = reasons
            row["message"] = "事前承認では送信しませんでした（" + " ".join(reasons) + "）。" + row["message"]
    elif result.get("authorized_by"):
        row["authorized_by"] = result["authorized_by"]
    return row


# The audits that follow the whole app tree. Each has to pass again before anything is sent, so an approval does not hang
# on them: a README edit changes their keys and nothing of what is submitted.
AUDIT_KEYS = {"source", "build_preflight", "finding_review"}


def approved_view(db, release, action, summary, sections):
    """What an approval is tied to: the summary without what a new reading or an audit of the same build changes."""
    before = summary["before"]
    return {**{key: value for key, value in summary.items() if key != "approval_packet_sha256"},
            "before": {key: before.get(key) for key in ("app", "platform", "version_id", "build", "build_id", "release_type")},
            "evidence": {key: value for key, value in summary["evidence"].items() if key not in AUDIT_KEYS},
            "approved_packet_sha256": fingerprint(approved_sections(sections)),
            # An approval ends with the submission it was for, even when nothing else changed after a rejection.
            "returned": sum(row["state"] == "closed_by_rejection" for row in history(db, release, action))}


# How long a request without an answer is left alone before the store's "not sent" is believed. Launch Tower's own margin:
# Apple states no time. Sending again names the same review submission, so it cannot create a second one.
RESEND_AFTER = timedelta(minutes=10)
# The same for a build, by how the Transporter run ended. The run itself is cut off after an hour, and Apple's help names
# 24 hours in processing as the point where something may be wrong (view-builds-and-metadata, read 2026-12-16).
UPLOAD_AGAIN_AFTER = {"requested": timedelta(hours=24)}
UPLOAD_CUT_OFF = timedelta(hours=1)


def earlier_upload(db, release, adapter, platform, row):
    """What became of an earlier upload of this build that shows no build in the store. Returns `processing` while Apple
    has it and `resend` when it never arrived. Raises when Apple refused it, or while it is too early to tell."""
    seen = apple_results.build_upload(adapter, release, platform)
    if seen["lookup"] == "unconfirmed":
        raise ValueError("前回の投入がAppleに届いたかを読み取れません。App Store Connectのビルドのアップロード欄を確認してください。")
    if seen.get("state") in ("PROCESSING", "COMPLETE"):
        return "processing"
    if seen.get("state") == "FAILED" and row["state"] != "failed":
        save_operation(db, release, "upload-build", row["digest"], "failed", {"upload": seen["id"]})
        reasons = "／".join(" ".join(filter(None, (item["code"], item["description"]))) for item in seen["errors"])
        raise ValueError("Appleがこのビルドを受け付けませんでした。" + (f"理由: {reasons}。" if reasons else "理由はApp Store Connectで確認してください。")
                         + "直してビルドし直せば、同じビルド番号で投入できます。")
    if row["state"] == "failed":
        return "resend"
    left = (datetime.fromisoformat(row["time"]) + UPLOAD_AGAIN_AFTER.get(row["state"], UPLOAD_CUT_OFF) - datetime.now(timezone.utc))
    if left > timedelta(0):
        raise ValueError(f"前回の投入は、まだAppleに届いたと確認できません。反映の遅れと区別するため、あと{int(left.total_seconds() // 60) + 1}分待ってから"
                         "同じ操作をやり直してください。届いていなければ、同じビルドを投入し直します。")
    return "resend"


def submission_outcome(adapter, details, remote):
    """The store's own word on an earlier submit request, or None when the adapter has none. `draft`: it was not sent."""
    read = getattr(adapter, "submission_outcome", None)
    # Google Play names a release by its track and has no version ID.
    return read(details, remote.get("version_id")) if read and (remote.get("version_id") or remote.get("track")) else None


def never_sent(row, details, remote, outcome):
    """True when the store still holds the submission as a draft, unchanged, long enough after the request.
    Raises while it is too early to tell."""
    from stores import StoreError
    before = details.get("before") or {}
    if outcome != "draft" or any(before.get(key) != remote.get(key) for key in ("app", "version_id", "build")):
        return False
    left = datetime.fromisoformat(row["time"]) + RESEND_AFTER - datetime.now(timezone.utc)
    if left > timedelta(0):
        raise StoreError(f"応答を受け取れず、ストアにはまだ反映されていません。反映の遅れと区別するため、あと{int(left.total_seconds() // 60) + 1}分待ってから"
                         "同じ操作をやり直してください。反映されないままなら、同じ承認で送り直します。")
    return True


def rejected_since(action, details, remote, release, outcome=None):
    """True when the store shows this same version rejected, so an earlier submit request of it has ended."""
    before = details.get("before") or {}
    if before.get("state") in REVIEW_REJECTED and outcome not in ("rejected", "ended"):
        # It was sent from a rejected state, so that state alone does not tell a new rejection from a late update.
        return False
    if action != "submit" or remote.get("state") not in REVIEW_REJECTED:
        return False
    if before.get("version_id") and remote.get("version_id") and before["version_id"] != remote["version_id"]:
        return False
    return not remote.get("build") or str(remote["build"]) == str(release["build"])


def dispatch_store(db, release, action, adapter, state=None, keys=None, approval=None, target=None, *,
                   save_approval=False, use_approval=False):
    from stores import StoreError

    remote = adapter.status(release)
    if action == "store-status":
        if reconciled := getattr(adapter, "reconciled", None):
            reconcile_requests(db, release, remote, reconciled)
        observation = fingerprint(remote)
        save_operation(db, release, action, observation, "observed", remote)
        return {"remote": remote, "console": state["console"]}
    for previous in history(db, release, action):
        details = json.loads(previous["data"])
        is_open = previous["state"] in {*OPEN_REQUEST, "received"}
        outcome = submission_outcome(adapter, details, remote) if action == "submit" and is_open else None
        if action == "publish" and remote.get("state") == "PENDING_DEVELOPER_RELEASE":
            # Still waiting for the developer's release: the request did not take effect.
            outcome = "draft"
        if is_open and rejected_since(action, details, remote, release, outcome):
            # The store rejected this version after the request: that request is over. A new submission of the same
            # build needs its own approval, because the state it is compared with (`before`) is the rejection now.
            save_operation(db, release, action, previous["digest"], "closed_by_rejection",
                           {**details, "closed_by": remote.get("state"), "closed_at": now()})
            continue
        if previous["state"] in {"running", "unknown", "requested"}:
            if adapter.reconciled(action, details["before"], remote, release, details):
                save_operation(db, release, action, previous["digest"], "received", details)
                return {"state": "received", "remote": remote}
            if never_sent(previous, details, remote, outcome):
                save_operation(db, release, action, previous["digest"], "not_sent", {**details, "closed_at": now()})
                if action == "submit":
                    turn_fix(db, release, "used", "recorded")
                continue
            raise StoreError("送信結果を確定できません。公式画面で対象版を確認してください。")
        if previous["state"] == "received":
            if adapter.reconciled(action, details["before"], remote, release, details):
                return {"state": "received", "remote": remote}
            return {"state": "reconciliation_required", "remote": remote,
                    "message": "受付を確認した操作と現在のストア状態が一致しません。再送せず公式画面で対象版と差分を確認してください。"}

    require_ready(state, ("publication",))
    operation = adapter.describe(action, release, remote)
    summary = {key: state[key] for key in ("app", "platform", "bundle", "store_id", "version", "build", "track")}
    summary.update({key: release.get(key) for key in ("price", "regions", "purchases", "publication", "first")})
    if release.get("region_scope") == WORLDWIDE:
        summary["region_scope"] = WORLDWIDE
    if release.get("region_excludes"):
        summary["region_excludes"] = release["region_excludes"]
    summary.update(operation, action=action, before=remote, evidence=keys, images=state["images"])
    if pack := pack_digest(release):
        summary["review_pack"] = pack
    artifact = next((item for item in state["checks"] if item["name"] == "artifact"), None)
    if artifact:
        summary["artifact_sha256"] = artifact.get("sha256")
    sections = []
    if target is not None:
        sections = review_sections(db, target, release, state, action, keys["metadata"])
        if "store_price_schedule" in operation:
            pricing = operation["store_price_schedule"]
            rows = [("配信地域（Apple地域ID）", "、".join(operation["store_territories"])),
                    ("基準地域", pricing["base_territory"])]
            rows.extend((item["territory"], f"{item['currency']} {item['price']} · "
                         f"{item['start'] or '開始済み'} 〜 {item['end'] or '期限なし'}") for item in pricing["prices"])
            sections.append(section("live_terms", "操作直前にストアで照合した配信地域・価格", rows))
        summary["approval_packet_sha256"] = fingerprint(comparable_sections(sections))
    view = approved_view(db, release, action, summary, sections)
    confirmation = fingerprint(view)
    authorized_by = None
    if use_approval:
        approvals = history(db, release, "authorization-" + action)
        matched = bool(approvals) and approvals[0]["digest"] == confirmation
        # An approval of this exact version comes first; the standing one is looked at only without it.
        saved = saved_setting(db, standing.setting_id(release)) if action == "submit" and target and not matched else None
        refused = standing.refusals(
            saved, target, release, state, remote, operation,
            any(row["state"] == "closed_by_rejection" for row in history(db, release, action)),
            saved_listing_draft(db, target, release, keys, state["images"])) if saved else []
        if saved and not refused:
            authorized_by = "standing_approval"
        elif not matched:
            previous = json.loads(approvals[0]["data"]) if approvals else {}
            return {"state": "approval_changed" if approvals else "confirmation_required",
                    "confirmation": confirmation, "summary": summary, "sections": sections,
                    "changes": changes_since(approved_sections(previous["sections"]) if "sections" in previous else None,
                                             approved_sections(sections)),
                    "changed_inputs": [key for key, value in view.items() if value != previous.get("approved", {}).get(key)],
                    **({"standing_refused": refused} if refused else {})}
        approval = confirmation
    if approval is None:
        return {"state": "confirmation_required", "confirmation": confirmation, "summary": summary, "sections": sections}
    if approval != confirmation:
        raise StoreError("確認後に内容が変わりました。対象版と差分を確認し直してください。")
    if save_approval:
        save_operation(db, release, "authorization-" + action, confirmation, "approved",
                       {"summary": summary, "sections": sections, "approved": view})
        return {"state": "approval_saved", "confirmation": confirmation, "summary": summary}
    if authorized_by:
        # Kept apart from the owner's own approvals, with what was sent, so it can be read afterwards.
        save_operation(db, release, "standing-" + action, confirmation, "used",
                       {"granted_at": saved["granted_at"], "summary": summary, "sections": sections})
    by = {"authorized_by": authorized_by} if authorized_by else {}
    if hasattr(adapter, "committing"):
        # Play keeps one open edit per user, and the submission builds its own.
        discard_play_edits(db, release, adapter)

        def committing(edit):
            summary["edit"] = edit
            save_operation(db, release, action, confirmation, "running", summary)
        adapter.committing = committing
    save_operation(db, release, action, confirmation, "running", summary)
    if action == "submit":
        turn_fix(db, release, "recorded", "used")
    try:
        adapter.apply(action, remote, operation)
    except StoreError as exc:
        save_operation(db, release, action, confirmation, "unknown" if exc.uncertain else "rejected", summary)
        if action == "submit" and not exc.uncertain:
            turn_fix(db, release, "used", "recorded")
        raise
    save_operation(db, release, action, confirmation, "requested", summary)
    observed = adapter.status(release)
    if adapter.reconciled(action, remote, observed, release, summary):
        save_operation(db, release, action, confirmation, "received", summary)
        return {"state": "received", "remote": observed, **by}
    return {"state": "requested", "remote": observed, **by}


def attest(db, profile, release, args):
    state, keys = snapshot(db, profile, release)
    if not args.note.strip():
        raise ValueError("確認結果・根拠を記録してください。")
    privacy_text.refuse(args.note, "確認結果")
    if args.check in {"device", "declarations", "storefront"} and any(
        item["name"] == "artifact" and item["state"] != "pass" for item in state["checks"]
    ):
        raise ValueError("対象成果物の署名と版を照合してから記録してください。")
    evidence = {"message": args.note.strip()}
    if args.check == "checklist":
        # 確認したときのルールを残す。あとでルールだけが変わったら、記録は消さずに見直しをすすめる（rules_update）。
        evidence["rules"] = rule_digests()
    if args.check == "publication" and args.outcome != "pass":
        # 誤った公開記録は、ストアが非公開と答える状態でも取り消せる。
        evidence.update(source="manual")
    elif args.check == "publication":
        if not release["regions"] or sorted(args.region or []) != release["regions"]:
            raise ValueError("予定地域すべてで対象版の入手を確認してください。")
        from stores import Apple, Google
        target = profile["targets"][release["platform"]]
        adapter = Google(target) if release["platform"] == "android" else Apple(target)
        remote = adapter.status(release)
        if not adapter.is_published(release, remote):
            raise ValueError("対象版が配信中であることをストアAPIから確認できません。")
        evidence.update(source="manual", regions=release["regions"], remote=remote, target=readback_scope(target))
    record(db, release, args.check, keys[args.check], args.outcome, evidence)
    return snapshot(db, profile, release)[0]


def environment_checks(folder, profile, target, release):
    checks = auth_checks(target, release) + capacity_checks(folder, profile["repo"], target, release)
    # 道具の不足は build_inputs（ビルドと成果物）に出るので、ここでは今の実行環境だけを足す。
    checks += build_readiness(target, release, profile["repo"], tools=False)
    checks.extend(device_choices(checklist(release, target)))
    if (inventory := device_inventory(target)) is not None:
        checks.append(inventory)
    return checks


def preflight(db, profile, release, with_store, folder=None):
    target = profile["targets"][release["platform"]]
    _, console = STORES[release["platform"]]
    try:
        source = git_source(Path(profile["repo"]))
        keys, legacy = context_keys(profile, target, release, source, [], {},
                                    declared=declaration_source(Path(profile["repo"])))
        plan_scope = keys["declaration_plan"]
        carry_forward(db, release, "declaration_plan", plan_scope, legacy["declaration_plan"])
    except (ValueError, OSError, subprocess.TimeoutExpired):
        keys, plan_scope = {}, None
    account_scope = keys.get("account") or fingerprint([readback_scope(target), release["id"]])
    checks = local_checks(target, release, profile["repo"])
    checks += environment_checks(folder or workspace(), profile, target, release)
    account = observe(db, release, "account", account_scope,
                      "管理画面で対象アプリ・権限を確認。本人確認・規約同意は表示された場合に本人が対応します。")
    plan_prompt = ("Data safety、年齢、広告、対象者、アプリアクセスの回答と担当を確認してください。" if release["platform"] == "android" else
                   "App Privacy、年齢、輸出コンプライアンスの回答と担当を確認してください。暗号化の回答はTestFlightの前にも確認します。")
    plan = (observe(db, release, "declaration_plan", plan_scope, plan_prompt) if plan_scope else
            finding("declaration_plan", "not_checked", plan_prompt))
    checks.extend([{**account, "title": "アカウント・契約の確認"},
                   {**plan, "title": "申告の準備"}])
    if target.get("preflight") and keys:
        configured = observe(db, release, "build_preflight", keys["build_preflight"],
                             "「監査・準備」でアプリ固有の配布設定を検査してください。")
        checks.append({**configured, "title": "アプリの事前検査"})
    call = "store_probe"
    receipt = observe(db, release, call, account_scope, "APIの読み取り照会は未実施です。")
    if with_store:
        result = probe_store(target, release)
        if target["platform"] != "android" and target.get("store_id"):
            source = f"https://api.appstoreconnect.apple.com/v1/apps/{target['store_id']}/appAvailabilityV2"
            with db:
                db.execute("INSERT INTO store_conditions(scope,field,value,source,time) VALUES (?,?,?,?,?)",
                           (readback_scope(target), "apple_territories", encoded(result.get("apple_territories", "unknown")), source, now()))
        if remote := result.get("remote"):
            phase = "production" if release["track"] == "production" else "test"
            save_readback(db, target, release, phase + "_store", "",
                          {**remote, "source": result["source"], "outcome": "observed", "version": release["version"]})
        if receipt["state"] == "pass":
            record(db, release, "store_probe_verified", account_scope, "pass",
                   {"message": receipt["message"], "observed_at": receipt.get("observed_at")})
        data = {key: result[key] for key in ("message", "outcome", "source") if key in result}
        record(db, release, call, account_scope, result["state"], {**data, "observed_at": now()})
        receipt = observe(db, release, call, account_scope, "")
    checks.append({**receipt, "title": "APIの読み取り結果"})
    if receipt["state"] != "pass":
        previous = observe(db, release, "store_probe_verified", account_scope, "")
        if previous["state"] == "pass":
            checks.append({**previous, "title": "前回の読み取り成功"})
    return {"preflight": {"app": profile["name"], "bundle": target["bundle"], "version": release["version"],
                          "build": release["build"], "track": release["track"], "console": console, "checks": checks,
                          "store_conditions": conditions_report(release, saved_conditions(db, target, release)),
                          "lead_times": lead_times(release["platform"], saved_conditions(db, target, release))}}


def verify_publication(db, profile, release):
    from stores import Apple

    if release["platform"] == "android":
        raise ValueError("Google Playの予定地域で配布版を確認し、公開確認の根拠を記録してください。")
    if not release["regions"]:
        raise ValueError("公開状況を照会する前に配信地域を登録してください。")
    _, keys = snapshot(db, profile, release)
    target = profile["targets"][release["platform"]]
    adapter = Apple(target)
    remote = adapter.status(release)
    rows = []
    outcome = "blocked"
    if not adapter.is_published(release, remote):
        message = "App Store Connectで対象版・ビルドの配信開始を確認できません。"
    else:
        for region in release["regions"]:
            row = adapter.public_storefront(region)
            rows.append({**row, "matches": row.get("version") == release["version"]})
        missing = [row["region"] for row in rows if not row["matches"]]
        if missing:
            message = f"対象版の公開を確認できない地域があります（{', '.join(missing)}）。"
        else:
            outcome = "pass"
            message = f"{', '.join(release['regions'])} のApp Storeで版 {release['version']} の公開を確認しました。"
    evidence = {"message": message, "source": "apple_public_storefront", "storefronts": rows, "remote": remote,
                "target": readback_scope(target)}
    record(db, release, "publication", keys["publication"], outcome, evidence)
    return {"state": "verified" if outcome == "pass" else "unconfirmed", **evidence}


def review_summary(db, release, sections, baseline):
    """Summarize the local packet only. Live terms are read again before approval."""
    fields = next(item["rows"] for item in sections if item["id"] == "release")
    values = {row["label"]: row["value"] for row in fields}
    rows = [{"label": "提出先", "value": values["対象"].removesuffix(" · production")},
            {"label": "予定地域", "value": values["予定地域"]},
            {"label": "価格", "value": "無料" if values["価格"] == "free" else values["価格"]},
            {"label": "公開方式", "value": values["公開方式"]}]
    effect = next(row["value"] for item in sections if item["id"] == "store"
                  for row in item["rows"] if row["label"] == "操作")
    if release.get("publication") == "manual" and release["platform"] != "android":
        effect = "審査に通った後、公開には別の承認が必要です。"
    approvals = history(db, release, "authorization-submit")
    prior = json.loads(approvals[0]["data"]).get("sections") if approvals else None
    if prior:
        source = "前回の承認"
    else:
        prior = baseline.get("sections")
        source = "保存した比較基準" if prior else None

    def local(items):
        return approved_sections([item for item in items if item["id"] != "live_terms"])

    return {"rows": rows, "effect": effect, "source": source,
            "changes": changes_since(local(prior), local(sections)) if prior else []}


def approval_packet(db, profile, release, action, save_baseline):
    state, keys = snapshot(db, profile, release)
    target = profile["targets"][release["platform"]]
    sections = review_sections(db, target, release, state, action, keys["metadata"])
    name = "approval-packet-" + action
    previous = observe(db, release, name, readback_scope(target), "")
    if save_baseline:
        recorded_at = now()
        record(db, release, name, readback_scope(target), "saved",
               {"message": "", "sections": sections, "recorded_at": recorded_at})
        previous = {"sections": sections, "recorded_at": recorded_at}
    packet = {"action": action, "sections": sections, "baseline_at": previous.get("recorded_at"),
              "changes": changes_since(previous.get("sections"), sections)}
    if action == "submit" and release["track"] == "production":
        packet["review_summary"] = review_summary(db, release, sections, previous)
    return {"approval_packet": packet}


UPLOAD_DESTINATION = {"android": "Play Consoleの対象トラックのリリース画面（App bundleのアップロード欄）"}


def upload_plan(release, files=None, readable_roots=None, stage_dir=None):
    """Size and place of what must go through a store screen, and the planned manual step if a browser tool cannot carry it.
    Read-only, except that `stage_dir` copies the non-secret files into that folder."""
    paths = list(files or ([release["artifact"]] if release.get("artifact") else []))
    if not paths:
        return {"route": "none", "summary": "アップロードする成果物が未登録です。署名済み成果物を登録してください。"}
    destination = UPLOAD_DESTINATION.get(release["platform"], "ストアのアップロード画面")
    result = uploads.plan(paths, destination, readable_roots or None)
    if stage_dir:
        result["staged"] = uploads.stage(paths, stage_dir)
        result["staged"]["note"] = ("コピーで解決するのは読める範囲の問題だけです。10MB以上は手動のドラッグ＆ドロップが必要です。鍵・認証情報とリンクはコピーせず、"
                                    "同じ名前のファイルは元の場所の構造のまま置き、既にあるファイルには上書きしません（collided）。")
    return result


def resume_release(db, profile, release, args, folder=None, *, inspect_devices=True):
    target = profile["targets"][release["platform"]]
    platform = target["platform"]
    if args.device and (platform not in ("ios", "android") or not args.device.strip() or len(args.device.strip()) > 120
                        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:%\[\]-]{0,255}", args.device_id)):
        raise ValueError("対象プラットフォームと端末の表示名、端末IDを確認してください。")
    local_issue = None
    try:
        state, keys = snapshot(db, profile, release)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        local_issue = str(exc) if isinstance(exc, ValueError) else "ローカルの配信設定・ソースを確認してください。"
        state = incomplete_snapshot(db, target, release, local_issue)
    phase = args.phase or state["workflow"]["default_phase"]
    if phase not in state["workflow"]["phases"]:
        return {"resume": {"id": release["id"], "phase": phase, "state": "skipped",
                            "message": "この版は指定した工程の対象外です。"}}
    progress = []
    advance = getattr(args, "run", False)
    folder = folder or workspace()
    environment = auth_checks(target, release) + capacity_checks(folder, profile["repo"], target, release)
    environment.extend(device_choices(state["intake"]))
    if inspect_devices and (inventory := device_inventory(target)) is not None:
        environment.append(inventory)
    results = None
    if args.store:
        announce("store", release)
        result = store_readback(target, release, phase)
        results = save_store_reading(db, target, release, phase, result)
        store_progress = {"check": "store", "outcome": result["outcome"]}
        if phase == "production" and result.get("source") == "app_store_connect_api" and result["outcome"] == "observed":
            from stores import Apple
            if any(row["state"] in {"running", "unknown", "requested"} for action in ("submit", "publish")
                   for row in history(db, release, action)):
                try:
                    if received := reconcile_requests(db, release, result, Apple(target).reconciled):
                        store_progress["received_operations"] = received
                except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired):
                    progress.append({"check": "store_operation", "outcome": "unconfirmed",
                                     "message": "送信した操作の受付は未確認です。再送せず対象の審査IDを公式画面で確認してください。"})
        if result.get("message"):
            store_progress["message"] = result["message"]
        progress.append(store_progress)
        if results:
            observed = results.get("outcome") == "observed"
            progress.append({"check": APPLE_RESULTS, "outcome": results["state"] if observed else "unconfirmed",
                             "message": results["summary"] if observed else results.get("message", "")})
    if args.device:
        alias = args.device.strip()
        announce("device", release)
        result = device_readback(target, release, args.device_id)
        save_readback(db, target, release, "device", alias, result)
        progress.append({"check": "device", "outcome": result["outcome"], "device": alias})
    if (getattr(args, "build_missing", False) and local_issue is None and target["build_method"] != "ci"
            and not (release.get("artifact") and Path(release["artifact"]).exists())):
        try:
            announce("build", release)
            build(db, profile, release, folder)
            state, keys = snapshot(db, profile, release)
            progress.append({"check": "build", "outcome": "verified"})
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            issue = str(exc) if isinstance(exc, ValueError) else "ビルドを完了できません。登録した出力を確認してください。"
            progress.append({"check": "build", "outcome": "unconfirmed", "message": issue,
                             **(exc.info if isinstance(exc, BuildStopped) else {})})
        save_operation(db, release, "resume-build", fingerprint([keys, phase]), progress[-1]["outcome"],
                       {"message": progress[-1].get("cause") or progress[-1].get("message")})
    environment.extend(build_readiness(target, release, profile["repo"]))
    selected = []
    if (args.prepare or advance) and local_issue is None:
        selected = state["workflow"]["pending_audits" if args.prepare else "automatic_audits"]
        for name in selected:
            announce(name, release)
            try:
                if name == "source":
                    artifact = next(item for item in state["checks"] if item["name"] == "artifact")
                    audit_source(db, profile, release, target, artifact, keys[name])
                elif name == "metadata":
                    audit_metadata(db, release, target, keys[name])
                else:
                    audit_build_preflight(db, profile, release, target, keys[name], folder)
                progress.append({"check": name, "outcome": "checked"})
            except (ValueError, OSError, subprocess.TimeoutExpired):
                message = "この確認を完了できませんでした。設定とツールを確認してください。"
                record(db, release, name, keys[name], "not_checked", {"message": message})
                progress.append({"check": name, "outcome": "unconfirmed",
                                 "message": message})
    if selected:
        try:
            state, keys = snapshot(db, profile, release)
        except (ValueError, OSError, subprocess.TimeoutExpired):
            local_issue = "ローカルの準備結果を読み戻せません。配信設定・ソースを確認してください。"
            attach_workflow(db, target, release, state)
    else:
        state.update(testing_section(db, target, release))
        attach_workflow(db, target, release, state, keys if local_issue is None else None)
    if advance and local_issue is None:
        attempted = set()
        while True:
            steps = state["workflow"]["phases"][phase]
            task = next((item for item in steps if item["code"] not in attempted and item["category"] == "runnable"
                         and item.get("command") and (args.prepare or not item.get("retry_only")) and (
                             item["code"] in {"qa", "registered_qa", "local_draft"}
                             or item["code"] == "publication" and args.store
                             or item["code"] == "upload_build" and getattr(args, "upload_build", False)
                             or item["code"] in {"apple_draft", "review_draft", "play_edit"}
                             and getattr(args, "apply_drafts", False)
                         )), None)
            if task is None:
                break
            code = task["code"]
            attempted.add(code)
            announce(code, release)
            issue = None
            try:
                result = execute(folder, db, argparse.Namespace(command=task["command"][0], id=release["id"]),
                                 already_locked=True)
                if code in {"qa", "registered_qa"}:
                    outcome = next(item["state"] for item in result["checks"] if item["name"] == "qa")
                else:
                    outcome = result.get("state", "checked")
                if code == "upload_build" and outcome == "build_verified":
                    save_readback(db, target, release, "production_store", "", {
                        **result["remote"], "source": "app_store_connect_api", "outcome": "observed", "version": release["version"]})
            except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
                outcome = "unconfirmed"
                issue = str(exc) if isinstance(exc, ValueError) else "実行を完了できません。対象版と保存済みの結果を再照合してください。"
            progress.append({"check": code, "outcome": outcome, **({"message": issue} if issue else {})})
            save_operation(db, release, "resume-" + code, fingerprint([keys, phase]), outcome, {"message": issue})
            try:
                state, keys = snapshot(db, profile, release)
            except (ValueError, OSError, subprocess.TimeoutExpired):
                local_issue = "準備後の状態を読み戻せません。配信設定とソースを確認してください。"
                break
    if (advance and getattr(args, "submit", False) and phase == "production" and local_issue is None
            and (platform in ("ios", "macos") or play_production(target, release))):
        # Nothing is sent here without an approval saved earlier, so the check is announced, not a submission.
        announce("approval", release)
        progress.append(submit_with_saved_approval(folder, db, release))
        try:
            state, keys = snapshot(db, profile, release)
        except (ValueError, OSError, subprocess.TimeoutExpired):
            local_issue = "送信後の状態を読み戻せません。対象版のストア状態を公式画面で確認してください。"
            attach_workflow(db, target, release, state)
    workflow = state["workflow"]
    steps = workflow["phases"][phase]
    if steps[0]["state"] != "complete":
        rows = environment
        # 成果物の手順が無い工程（テスト配信など）でも、失敗したビルドは次にすることに出す。
        artifact = next((item for item in state["checks"] if item["name"] == "artifact"), {})
        if (artifact.get("state") in ("pending", "blocked") and not any(item["code"] == "artifact" for item in steps)
                and (note := build_failure_note(db, release))):
            rows = [{"name": "build_failed", "title": "前回のビルド", "state": "blocked", "message": note,
                     "scope": "build_host", "resume_when": "ログで原因を確かめて直し、ビルドをやり直す。"}, *environment]
        steps.extend(decorate_steps(release, state, phase, environment_steps(rows)))
    runnable = list({tuple(item.get("command") or [item["code"]]): item for item in steps
                     if item["category"] == "runnable" and (item.get("command") or item.get("surface"))}.values())
    if phase == "test" and workflow["automatic_audits"] and not (args.prepare or advance):
        runnable.extend(decorate_steps(release, state, phase, [{
            "code": "local_audits", "title": "未確認の監査", "owner": "ai", "state": "ready",
            "command": ["resume", release["id"], "--phase", phase, "--prepare"],
            "reason": "未実施のソース・掲載原稿・アプリ固有の配布設定を確認できます。",
            "resume_when": "ローカルの監査を実行し、対象版に結果を記録する。"}]))
    if any(item["check"] in ("source", "metadata", "build_preflight") and item["outcome"] == "unconfirmed" for item in progress):
        runnable = [item for item in runnable if "--prepare" not in item.get("command", ())]
    locale_problems = locale_check.check(release.get("metadata"), target["locales"], platform)
    return {"resume": {"id": release["id"], "phase": phase, "state": steps[0]["state"], "steps": steps,
                       **({"locale_warnings": locale_problems} if locale_problems else {}),
                       "progress": progress, "workflow": workflow, "readbacks": state["readbacks"],
                       "checks": state["checks"], "runnable": runnable, "local_issue": local_issue,
                       "intake": state["intake"], "environment": environment, "store_conditions": state["store_conditions"],
                       "store_states": state.get("store_states", []),
                       "operations": operation_statuses(db, release),
                       **({"declaration_dependencies": dependencies.summary(dependencies.scan(profile["repo"], platform))}
                          if platform == "android" and phase == "production" else {}),
                       **({"apple_results": state["apple_results"]} if state.get("apple_results") else {}),
                       **({"upload_plan": upload_plan(release)} if release.get("artifact") and platform == "android" else {}),
                       **({"testing": state["testing"]} if "testing" in state else {})}}


def update_report(db, profile, release, audits=()):
    target = profile["targets"][release["platform"]]
    images, _ = inspect_images(release.get("pack"), target["platform"], target["locales"],
                               target["locales"][0], target.get("slots", {}))
    state, _ = snapshot(db, profile, release)
    artifact = next(item for item in state["checks"] if item["name"] == "artifact")
    rows = audits or [{"name": item["name"], "state": item["state"]} for item in state["checks"]
                      if item["name"] in ("source", "metadata", "build_preflight")]
    return updating.report(db, profile["repo"], target, release,
                           update_basis(release, git_source(Path(profile["repo"])), artifact), images,
                           [item["title"] for item in open_questions(checklist(release, target))], rows)


def adopt_update(folder, db, args):
    """Bring an already published app into the ledger for its next version, and audit it right away."""
    platform = args.platform
    app = args.app or guide.id_from(args.name, args.bundle)
    if not app:
        raise ValueError("登録済みの --app か、英字を含む --name、または --bundle を指定してください。")
    token(app)
    version, build_number = token(args.version), token(args.build)
    update = updating.settings({"published_version": args.published_version,
                                **({"published_ref": args.published_ref} if args.published_ref else {})})
    if version == update["published_version"]:
        raise ValueError("公開中の版より新しい版を指定してください。")
    row = db.execute("SELECT data FROM profiles WHERE id=?", (app,)).fetchone()
    repo = Path(json.loads(row["data"])["repo"]) if row else args.repo and args.repo.expanduser().resolve()
    if repo:
        git_source(repo)  # Fail before anything is registered: the audits need the source under Git.
    inputs = folder / "updates" / app
    inputs.mkdir(parents=True, exist_ok=True)
    if row:
        profile = json.loads(row["data"])
        if platform not in profile["targets"]:
            raise ValueError("登録済みのプロファイルに対象ストアがありません。プロファイルへ追加して register してください。")
        target = profile["targets"][platform]
        stated = (("--repo", args.repo and str(args.repo.expanduser().resolve()), profile["repo"]),
                  ("--bundle", args.bundle, target["bundle"]), ("--method", args.method, target["build_method"]),
                  ("--store-id", args.store_id, target.get("store_id")))
        differing = [flag for flag, given, current in stated if given and given != current]
        if differing:
            raise ValueError(f"登録済みの内容と異なります（{'、'.join(differing)}）。ストアIDの追加は store-ids、"
                             "その他の変更は設定ファイルを直して register してください。")
    else:
        if not (args.name and args.repo and args.bundle and args.method):
            raise ValueError("未登録のアプリは --name --repo --bundle --method を指定してください。")
        target = {"bundle": args.bundle, "build_method": args.method}
        if args.method == "flutter" and platform in guide.COMMANDS:
            target["build_command"] = guide.COMMANDS[platform][0]
        if platform == "android":
            target["store_id"] = args.bundle
        if args.store_id:
            target["store_id"] = args.store_id
        source = inputs / "profile.json"
        source.write_text(json.dumps({"id": app, "name": args.name, "repo": str(args.repo.expanduser().resolve()),
                                      "targets": {platform: target}}, ensure_ascii=False, indent=2) + "\n")
        execute(folder, db, argparse.Namespace(command="register", file=source))
        profile = fetch(db, "profiles", app)
    identifier = "/".join((app, platform, version, build_number, "production"))
    paths = {key: str(path.expanduser().resolve()) for key, path in (("metadata", args.metadata), ("pack", args.pack)) if path}
    existing = db.execute("SELECT data FROM releases WHERE id=?", (identifier,)).fetchone()
    if existing:
        # Keep everything already recorded for this version; only add what this call states.
        with lock(folder / (app + ".lock")):
            release = fetch(db, "releases", identifier)
            release.update(paths, update=update, first=False)
            save_config(db, "releases", release)
    else:
        source = inputs / f"release-{platform}.json"
        value = {"app": app, "platform": platform, "version": version, "build": build_number,
                 "track": "production", "first": False, "update": update, **paths}
        if profile["targets"][platform]["build_method"] == "flutter" and platform in guide.COMMANDS:
            value["artifact_pattern"] = str(Path(profile["repo"]) / guide.COMMANDS[platform][1])
        source.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
        execute(folder, db, argparse.Namespace(command="release", file=source))
    fill_build_settings(folder, db, app, account=not row)
    with lock(folder / (app + ".lock")):
        profile, release = fetch(db, "profiles", app), fetch(db, "releases", identifier)
        # The audits are part of starting an update, so an update can never proceed without them having been tried.
        try:
            audit(db, profile, release)
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            failed = str(exc) if isinstance(exc, ValueError) else "監査を完了できません。ツールと設定を確認してください。"
        else:
            failed = ""
        state, _ = snapshot(db, profile, release)
        audits = [{"name": item["name"], "state": item["state"]} for item in state["checks"]
                  if item["name"] in ("source", "metadata", "build_preflight")]
        if not release.get("metadata"):
            audits = [item for item in audits if item["name"] != "metadata"]
            audits.append({"name": "metadata", "state": "pending", "message": "--metadata で掲載原稿を指定すると監査します。"})
        if failed:
            audits.append({"name": "audit", "state": "not_checked", "message": failed})
        return {"update": update_report(db, profile, release, audits)}


def record_update(db, profile, release, args):
    if not release.get("update"):
        raise ValueError("公開中アプリの更新として登録した版を指定してください（`update`）。")
    target = profile["targets"][release["platform"]]
    state, _ = snapshot(db, profile, release)
    artifact = next(item for item in state["checks"] if item["name"] == "artifact")
    item = next((row for row in updating.checks_for(release["platform"]) if row["id"] == args.item), {})
    if item.get("depends") == "artifact" and args.outcome == "ok" and artifact["state"] != "pass":
        raise ValueError("対象成果物の署名と版を照合してから記録してください。")
    if args.values_json is not None:
        if args.item != "store.listing_text":
            raise ValueError("--values-json は store.listing_text の照合に使います。")
        try:
            values = json.loads(args.values_json)
        except ValueError:
            raise ValueError("値をJSONオブジェクトで指定してください。") from None
        outcome, message = updating.compare_listing(release.get("metadata"), target["locales"], release["platform"], values)
    else:
        if not args.outcome:
            raise ValueError("--outcome を指定してください。")
        if args.item == "store.listing_text" and args.outcome == "ok":
            raise ValueError("掲載文の一致は --values-json で画面の文を渡して照合してください。")
        outcome, message = args.outcome, updating.checked_note(args.note)
    source = console_source(args.source, target) if args.source else None
    updating.save(db, target, release, update_basis(release, git_source(Path(profile["repo"])), artifact),
                  args.item, outcome, message, now(), source)
    return {"recorded": {"item": args.item, "state": outcome, "note": message},
            "update": update_report(db, profile, release)}


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=workspace())
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    commands.add_parser("worker", help="macOSアプリが使う常駐の配信エンジン。1行のJSON要求ごとに1行のJSONで答え、標準入力が閉じると終わる")
    commands.add_parser("migrate")
    migration = commands.add_parser("migrate-workspace", help="改名前（StoreGate）の保存先を、新しい保存先（LaunchTower）へ引き継ぐ。"
                                    "既定は予行で何も書かない。--apply でコピー・比較・切替までを行い、旧保存先には触れない")
    migration.add_argument("--apply", action="store_true", help="予行ではなく、実際にコピー・比較・切替を行う")
    migration.add_argument("--from", dest="source", type=Path, help="移行元。既定は旧保存先")
    migration.add_argument("--to", dest="dest", type=Path, help="移行先。既定は新しい保存先")
    migration.add_argument("--skip-sample", action="store_true", help="訓練モードの記録（StoreGate Prototype）を移さない")
    commands.add_parser("legacy").add_argument("legacy_id")
    commands.add_parser("register").add_argument("file", type=Path)
    commands.add_parser("release").add_argument("file", type=Path)
    defaults = commands.add_parser("defaults", help="新規本番案件の配信地域の既定値を表示・変更する")
    defaults.add_argument("--regions", choices=(WORLDWIDE, "unset"))
    intake = commands.add_parser("intake", help="案件の開始時の確認リストを表示・保存する")
    intake.add_argument("id")
    intake.add_argument("--answers-json", help="確認リストのキーと回答をJSONで保存する")
    intake.add_argument("--revision", help="表示した確認リストの更新確認値")
    intake.add_argument("--reuse-from", help="同一ストア・同一トラックで方針を確認済みの案件ID")
    intake.add_argument("--reuse", action="append", choices=sorted(REUSABLE), help="本人が引き継ぐと決めた項目")
    doctor = commands.add_parser("doctor", help="このマシンで配信に必要なツールと認証の有無を、読み取りだけで診断する")
    doctor.add_argument("id", nargs="?", help="登録済みの対象版。省略時は --platform を指定")
    doctor.add_argument("--platform", action="append", choices=sorted(STORES), help="対象ストア（複数可）")
    first = commands.add_parser("start", help="初回ガイド。登録前の質問を少しずつ聞き、案件の登録まで案内する")
    first.add_argument("--answers-json", help="質問のキーと回答をJSONで保存する")
    first.add_argument("--accept-defaults", action="store_true", help="この回で既定が決まっている質問（ポリシーの置き場所＝GitHub Pages）を、既定のまま保存する。--answers-json があればそちらを優先")
    first.add_argument("--app", help="登録済みのアプリID。--missing と一緒に使う")
    pace = first.add_mutually_exclusive_group()
    pace.add_argument("--quick", action="store_true", help="まず登録だけ：配信する国・ポリシーの置き場所・連絡先・掲載文・テスター・申告・カテゴリの回を後回しにし、登録した後に --app <ID> --missing で答える")
    pace.add_argument("--full", action="store_true", help="--quick で後回しにした回も、登録の前に聞く進め方に戻す")
    first.add_argument("--missing", action="store_true", help="登録済みのアプリに、まだ答えていない質問だけを表示する。--answers-json を付けると、その答えだけを足す（答え済みの値は上書きしない）")
    first.add_argument("--adopt-proposal", action="store_true", help="アプリのフォルダから出した推奨値を採用して保存する。直す項目は --answers-json で指定する")
    first.add_argument("--screen", action="store_true", help="画面の表示に使う項目だけを返す（手順・環境確認などを省いて速くする）")
    first.add_argument("--finish", action="store_true", help="回答から登録用の設定ファイルを作る（登録はしない）")
    first.add_argument("--register", action="store_true", help="確認した設定ファイルをこの端末の案件として登録する（ストアには何も送らない）")
    first.add_argument("--id", dest="app_id", help="内部IDを指定する。名前から作ったIDを別のアプリがすでに使っているときに使う（ストアには出ない）")
    chrome = commands.add_parser("chrome-trial", help="Chrome ウェブストア初回登録のローカル試運転（送信なし）")
    chrome.add_argument("repo", type=Path)
    chrome.add_argument("archive", type=Path)
    chrome_go = commands.add_parser("chrome-go", help="信頼済みプロジェクトの QA から Chrome 実ストア下書き保存・検査まで（日英・一般公開・全地域・無料）")
    chrome_go.add_argument("repo", type=Path)
    chrome_go.add_argument("--prepare-only", action="store_true", help="ブラウザを開かず従来の手順を生成")
    chrome_go.add_argument("--create-new", action="store_true", help="初回作成が明示承認された場合のみ")
    draft_chrome = commands.add_parser("chrome-draft", help="既存 Chrome ドラフトを更新するブラウザ手順を生成")
    draft_chrome.add_argument("repo", type=Path)
    draft_chrome.add_argument("archive", type=Path)
    draft_chrome.add_argument("--create-new", action="store_true", help="初回作成を明示承認した場合のみ。既存候補があれば停止")
    draft_chrome.add_argument("--publisher", help="ID を両方省略するとログイン済みの投稿者を自動探索")
    draft_chrome.add_argument("--item", help="ID を両方省略するとログイン済みの投稿者を自動探索")
    draft_chrome.add_argument("--evidence-dir", type=Path, help="検査記録の保存先（既定は ZIP 横の chrome-evidence）")
    draft_chrome.add_argument("--upload-images", action="store_true", help="確認済みの掲載画像を空き枠へ追加")
    draft_chrome.add_argument("--apply-privacy", action="store_true", help="確認済みのプライバシー申告を反映（宣誓を除く）")
    draft_chrome.add_argument("--apply-distribution", choices=["public-all-free"],
                              help="一般公開・全地域・無料を未公開の下書きに反映")
    draft_chrome.add_argument("--resume-revision")
    draft_chrome.add_argument("--resume-crx", type=Path)
    going = commands.add_parser("go", help="アプリのフォルダを渡すと、確認票1枚で登録し、手元でできる作業を進め、残りを担当ごとに示す。何度でもやり直せる")
    going.add_argument("target", help="アプリのフォルダ、または登録済みのアプリID")
    going.add_argument("--accept", help="本人が見て了承した確認票の確認値（confirmation）")
    going.add_argument("--answers-json", help="確認票の質問への答えと、推奨値から直す項目をJSONで指定する")
    going.add_argument("--id", dest="app_id", help="内部IDを指定する（ストアには出ない）")
    going.add_argument("--no-build", action="store_true", help="ローカルビルドをしない")
    going.add_argument("--wait", type=int, choices=range(0, 121), metavar="分", help="別のビルドやメモリ不足が収まるのを待つ上限（0〜120分、既定は10分）。過ぎたら理由を示して先へ進む")
    going.add_argument("--to-store", action="store_true", help="ストアの照会・ビルド投入・下書き反映まで進める。審査への送信は、版ごとの承認か事前承認があるときだけ。公開はしない")
    plan = commands.add_parser("fix-plan", help="ガード指摘の修正案を読み取りだけで表示する（ファイルは変更しない）")
    plan.add_argument("id", nargs="?", help="登録済みの対象版")
    plan.add_argument("--repo", type=Path, help="登録前に確認するアプリのフォルダ")
    updated = commands.add_parser("update", help="公開中のアプリを台帳に取り込み、次の版の更新を始める（監査も実行する）")
    updated.add_argument("--app", help="登録済みのアプリID。未登録なら --name（英字がなければ --bundle の末尾）から作る")
    updated.add_argument("--name")
    updated.add_argument("--repo", type=Path)
    updated.add_argument("--bundle")
    updated.add_argument("--method", choices=("flutter", "xcode", "gradle", "ci"))
    updated.add_argument("--platform", choices=sorted(STORES), required=True)
    updated.add_argument("--version", required=True, help="これから出す版")
    updated.add_argument("--build", required=True)
    updated.add_argument("--published-version", required=True, help="ストアで公開中の版")
    updated.add_argument("--published-ref", help="公開版のコミットかタグ。権限・保存形式の差分を照合する")
    updated.add_argument("--store-id", help="ストアのアプリID（公開情報）")
    updated.add_argument("--metadata", type=Path, help="掲載原稿のフォルダ")
    updated.add_argument("--pack", type=Path, help="素材パックのフォルダ")
    commands.add_parser("update-status", help="更新固有の点検の残りと、本人への依頼一覧を表示する").add_argument("id")
    noted = commands.add_parser("update-record", help="更新固有の点検結果を記録する")
    noted.add_argument("id")
    noted.add_argument("item")
    noted.add_argument("--outcome", choices=("ok", "needs_change", "not_applicable", "waiting_person"))
    noted.add_argument("--note")
    noted.add_argument("--values-json", help="store.listing_text のみ。画面の掲載文を {言語: {項目: 文}} で渡す")
    noted.add_argument("--source", help="読み取った管理画面のURL")
    commands.add_parser("tester-check", help="標準入力のテスターのメールアドレスを数える（件数と無効の位置だけを出す。アドレスは保存も表示もしない）")
    looked = commands.add_parser("published-check", help="公開中の版とBundle IDを、Appleの公開情報と照合する（実行したときだけ通信する。読み取りだけで、何も保存しない。手入力は書き換えない）")
    looked.add_argument("--store-id", required=True, help="App Storeの数字のアプリID（URLやアプリ名は受け取らない）")
    looked.add_argument("--country", required=True, help="照合するストアの国コード（例: jp）。公開情報は国で違う")
    looked.add_argument("--published-version", help="手入力した公開中の版。指定すると照合する")
    looked.add_argument("--bundle", help="手入力したBundle ID。指定すると照合する")
    previewed = commands.add_parser("preview-check", help="App Preview動画のヘッダーを読み、Appleの仕様（拡張子・容量・長さ・解像度・コーデック）と照合する（読み取りだけ。何も保存しない）")
    previewed.add_argument("path", help="動画ファイル、または動画の入ったフォルダ（フォルダでは、名前が「.」で始まるファイルとフォルダ、たとえば ._clip.mov は読まない）")
    previewed.add_argument("--kind", choices=("iphone", "ipad", "mac", "tv", "vision"), help="動画の対象。指定すると、その種類の解像度だけを受け付ける")
    creative = commands.add_parser("creative-check", help="素材パックの02_images/creative/{header,search,universal}にある、App Storeのヘッダー・検索アート・共通の1枚を、Appleの規格（寸法・形式・アルファチャンネル）と照合する（任意の画像なので、無いことは問題にしない。読み取りだけで、何も保存しない）")
    creative.add_argument("pack", help="素材パックのフォルダ")
    device = commands.add_parser("device-capture", help="起動中のiOSシミュレータ、またはadbにつながったAndroid端末の画面を、指定したフォルダへ撮る（シミュレータ・エミュレータ・アプリは起動しない。何も保存・送信しない）")
    device_actions = device.add_subparsers(dest="device_action", required=True)
    device_list = device_actions.add_parser("list", help="起動中のシミュレータ（--platform android ではadbにつながった端末）を一覧する（読み取りだけ）")
    device_list.add_argument("--platform", choices=("ios", "android"), default="ios", help="対象（既定 ios）。android はadbサーバーが動いているときだけ（adbサーバーは起動しない）")
    device_shot = device_actions.add_parser("shot", help="起動中のシミュレータ（--platform android ではAndroid端末）の画面を、PNG1枚として撮る")
    device_shot.add_argument("--platform", choices=("ios", "android"), default="ios", help="対象（既定 ios）。android は画面を1枚撮る。--language（複数可）と --recreate を付けたときだけ、エミュレータのアプリ別言語を一時的に変えて元へ戻す。変える前に、アプリのAPKにある言語を読み、無い言語は注記で名指しする（撮るのは止めない）。--clean-status-bar を付けたときだけ、エミュレータのステータスバーを撮影の間だけデモモードで固定して元へ戻す")
    device_shot.add_argument("--allow-physical", action="store_true", help="--platform android のとき、実機（エミュレータではない端末）を撮ってよいと明示する。画面に通知や個人情報が写ることがある")
    device_shot.add_argument("--device", required=True, help="`device-capture list` に出た端末ID（iOSはUUID、Androidはシリアル）")
    device_shot.add_argument("--out", required=True, help="撮った画像を置くフォルダ（Launch Towerの作業領域・リポジトリ・素材パックの外。既存ファイルは上書きしない）")
    device_shot.add_argument("--app", help="起動しているか確認するアプリのバンドルID（Androidはパッケージ名）。起動はしない")
    device_shot.add_argument("--clean-status-bar", action="store_true", help="撮影の間だけステータスバーを9:41・電波とバッテリー満タンにし、撮影後に元へ戻す。--platform android では、エミュレータだけ、SystemUIのデモモードで時刻10:10・Wi-Fi満タン・モバイル回線の表示なし・電池100%%・通知アイコンなしに固定し、撮影後にデモモードを終えて sysui_demo_allowed を元の値へ戻す（既にデモモードなら変えずに止める）")
    device_shot.add_argument("--language", action="append", help="アプリをこの言語で再起動してから撮る（ja・en-US・zh-Hans の形）。--app と --relaunch が必要。複数回指定すると（最大10個）言語ごとに撮り、<出力先>/<言語>/ に入れる。言語ごとに地域も渡すときは、en=en_GB のように「言語=地域」の形にする。撮影後は言語の指定なしで1回だけ再起動し直す Androidでも複数回指定でき（最大10個。en-GB のように地域も含めた言語タグで、「言語=地域」の形は使えない）、--app と --recreate が必要。アプリを再起動せず、端末のアプリ別言語を言語ごとに一時的に変えて撮り、全部撮り終えた後に元の値へ1回だけ戻す。1つなら <出力先> に、複数なら <出力先>/<言語>/ に入れる")
    device_shot.add_argument("--recreate", action="store_true", help="--platform android で --language を使うために、端末に残るアプリ別言語の設定を一時的に変えて、アプリの画面（Activity）を作り直させてよいと明示する。撮影後に元の値へ戻す。エミュレータだけ（Android 13以降）。変える前に、アプリのAPKをこのMacの一時フォルダへ写し、SDKのaapt2で持つ言語を読む（端末は変えない。写したAPKは読み終えたら消す。aapt2が無ければ確認できなかったと書いて撮る）")
    device_shot.add_argument("--drop-alpha", action="store_true", help="--platform android のとき、撮った画像（NN.png）の横に、アルファチャンネルを外した別ファイル（NN-no-alpha.png。Google Playが求めるアルファなしの24ビットPNG）を新しく作る。全画素が不透明なときだけ作り、透明な画素があれば背景の色を決めずに作らない。元の画像は変えず、既存のファイルは上書きしない。作った後に読み戻し、全画素の色が元と同じことを確かめる")
    device_shot.add_argument("--relaunch", action="store_true", help="--language のためにアプリを終了して起動し直してよいと明示する（再起動前の画面には戻らない）")
    device_shot.add_argument("--locale", help="--language を1つだけ指定したときに一緒に渡す地域（ja_JP の形）。省くと、ja-JP のように地域付きの言語のときだけ自動で作る。複数の言語では、--language en=en_GB の形で言語ごとに渡す（--locale とは一緒に使えない）")
    device_shot.add_argument("--wait", type=int, help="再起動してから撮るまで待つ秒数（0〜120、既定8）。撮りたい画面まで手で進める時間にも使える。Androidでは、言語を変えてから撮るまで（既定5。言語ごと）")
    device_shot.add_argument("--open-url", action="append", help="再起動して待った後、このリンク（アプリがInfo.plistに宣言した独自スキームのもの。myapp://screen の形）を開いてから撮る。--language が必要。1回の実行に1つ。Webのリンクは開かない。?と#以降は結果に出さない")
    device_shot.add_argument("--open-wait", type=int, help="リンクを開いてから撮るまで待つ秒数（0〜60、既定3）。--open-url と一緒に指定する")
    device_shot.add_argument("--require-system-language", action="store_true", help="--language を1つだけ指定するときに、シミュレータ本体の言語がその言語と同じでなければ、何も変えずに止める（本体の言語は変えない。キーボードや権限のダイアログも揃えて撮るための確認）")
    device_put = device_actions.add_parser("import", help="撮った画像を、登録済みの対象版の素材パックと画像マニフェストへ取り込む。既定は計画の表示だけで、何も書かない。画像を自分で見てから --reviewed <値> を付けたときだけ、コピーして書く（元の画像は変えない・既存の画像は上書きしない・ストアへは送らない）")
    device_put.add_argument("id", help="対象版のID（登録済みの素材パックと言語を使う。iOSとAndroid（Google Play）の対象版）")
    device_put.add_argument("--from", dest="source", required=True, help="`device-capture shot` の --out のフォルダ（NN.png、または言語フォルダ/NN.png）、または `screenshot-compose render` の --out のフォルダ（加工の記録 compose-sheet.json のとおりに取り込む）")
    device_put.add_argument("--locale", help="言語フォルダのない撮影フォルダの言語（対象版の言語コード。iOSは ja・en-US、Google Playは ja-JP・en-US など）")
    device_put.add_argument("--locale-map", action="append", metavar="言語フォルダ=言語コード", help="言語フォルダを対象版のどの言語にするか（例 fr=fr-FR）。表にない言語は、これで指定したときだけ取り込む。複数回指定可")
    device_put.add_argument("--slot", choices=("ipad", "iphone", "iphone-medium", "phone", "tablet-7", "tablet-10"), help="入れる掲載枠。iOSは省略すると寸法から決める（Dynamic Island の大型は iphone、中型は iphone-medium、iPad は ipad）。決められない寸法は、これで指定したときだけ取り込む。Google Playは寸法から決めないので phone・tablet-7・tablet-10 のどれかを指定する（省略すると取り込まずに、寸法が入る枠の候補を示す）")
    device_put.add_argument("--pick", nargs="+", metavar="NN", help="取り込む画像の番号（01 03 のように）。省略すると、すべて")
    device_put.add_argument("--reviewed", metavar="値", help="計画の表示に出た確認値。画像を自分で見て確かめた後だけ付ける。付けると取り込む")
    device_put.add_argument("--replace-stale", action="store_true", help="加工したフォルダ（screenshot-compose）の画像で、素材パックの同じ言語・枠・番号・寸法の古い画像のうち、元（撮影画像・キャプション・テンプレートなど）が取り込んだ後に変わったもの（stale）だけを差し替える。古い画像は同じフォルダに <名前>.<ハッシュ12桁>.bak として残し、削除しない。元が変わっていない画像には触れない。計画の表示と --reviewed の流れは同じ")
    compose_cmd = commands.add_parser("screenshot-compose", help="撮った画像に背景・端末の枠・キャプションを付けたストア用の画像を、指定したフォルダへ書き出す（元の画像と素材パックは変えない。何も送信しない。macOSでだけ描ける）")
    compose_actions = compose_cmd.add_subparsers(dest="compose_action", required=True)
    compose_render = compose_actions.add_parser("render", help="テンプレートと掲載原稿のキャプション（listing/<platform>/<言語>/screenshot_captions.json）から画像を作る。文面・コントラスト・文字の大きさ・寸法を確かめ、1つでも止まる理由があれば何も書かない")
    compose_render.add_argument("id", help="対象版のID（登録済みの言語・掲載原稿のフォルダ・ストアを使う。iOSとAndroid（Google Play）の対象版）")
    compose_render.add_argument("--from", dest="source", action="append", required=True, metavar="[枠=]フォルダ", help="`device-capture shot` の --out のフォルダ（NN.png、または言語フォルダ/NN.png）。複数回指定可。先頭に掲載枠を付けると（例 iphone=フォルダ、tablet-7=フォルダ）、その種類の寸法だけを描き、取り込みもその枠に入る")
    compose_render.add_argument("--template", required=True, help="加工のテンプレート（JSON。例 templates/screenshot-compose.example.json）")
    compose_render.add_argument("--out", required=True, help="書き出すフォルダ（新規か空。Launch Towerの作業領域・リポジトリ・素材パックの外）。<幅>x<高さ>/<言語>/NN.png として書く")
    compose_render.add_argument("--locale", help="言語フォルダのない撮影フォルダの言語（対象版の言語コード）")
    compose_render.add_argument("--locale-map", action="append", metavar="言語フォルダ=言語コード", help="言語フォルダを対象版のどの言語にするか（例 fr=fr-FR）。複数回指定可")
    compose_render.add_argument("--pick", nargs="+", metavar="NN", help="加工する画像の番号（01 03 のように）。省略すると、すべて")
    compose_render.add_argument("--size", action="append", metavar="幅x高さ", help="出力の寸法（例 1290x2796）。複数回指定可で、各寸法は同じ種類の端末の撮影画像に使う。省略すると元の画像と同じ寸法。Appleは公式の寸法表にある寸法、Google Playは範囲内の寸法だけ")
    compose_render.add_argument("--font", help="使うフォントファイル（.ttf・.otf・.ttc・.otc。本人が持っているもの）。省略するとmacOSのシステムフォント（日本語はヒラギノ）")
    compose_feature = compose_actions.add_parser("feature", help="Google Playのフィーチャーグラフィック（1024×500）を、掲載原稿のアプリ名（name.txt）と、本人が書いたキャッチコピー（screenshot_captions.json の feature.catchphrase）と、指定したアイコンから作る。文面・コントラスト・文字の大きさを確かめ、止まる理由があれば何も書かない")
    compose_feature.add_argument("id", help="対象版のID（Google Play（Android）の対象版）")
    compose_feature.add_argument("--template", required=True, help="フィーチャーグラフィックのテンプレート（JSON。例 templates/feature-graphic.example.json）")
    compose_feature.add_argument("--out", required=True, help="書き出すフォルダ（新規か空。Launch Towerの作業領域・リポジトリ・素材パックの外）。1024x500/<言語>/01.png として書く")
    compose_feature.add_argument("--icon", help="入れるアプリのアイコン（正方形のPNG）。省略するとアイコンなし")
    compose_feature.add_argument("--locale", action="append", help="作る言語（対象版の言語コード）。複数回指定可。省略すると対象版のすべての言語")
    compose_feature.add_argument("--font", help="使うフォントファイル（.ttf・.otf・.ttc・.otc。本人が持っているもの）。省略するとmacOSのシステムフォント")
    pages_draft = commands.add_parser("pages-draft", help="保存済みの申告から、プライバシーポリシーとサポートページの下書きHTML（日本語・英語）を、指定したフォルダに書き出す。固定の文を回答で選ぶだけで、AIは書かない。メールは環境変数 LAUNCHTOWER_PAGES_CONTACT_EMAIL で渡し、HTML以外には書かない")
    pages_draft.add_argument("id", help="対象版のID（申告はアプリごとに共通）")
    pages_draft.add_argument("--out", required=True, help="書き出すフォルダ（新規か空。Launch Towerの作業領域とリポジトリの外）")
    pages_draft.add_argument("--approved", action="store_true", help="本人が内容を読んで承認した後だけ付ける。下書きの帯と印を付けずに出力する")
    checked = commands.add_parser("pages-check", help="ポリシー・サポートページの置き場所を、ネットワークで確認する（明示したときだけ。URLは保存しない）")
    checked.add_argument("--repo", help="アプリのフォルダ。GitHubリモートがあれば、リポジトリが公開かを確認する")
    checked.add_argument("--url", action="append", default=[], help="開けるか確認するhttpsのURL（複数可。結果にはホスト名と状態だけを出す）")
    linked = commands.add_parser("pages-connect", help="GitHub Pagesで公開するために、GitHubとつなぐ手順を示す。--check だけが読み取りでネットワークに触れる")
    linked.add_argument("--repo", help="アプリのフォルダ（リモートの有無を読む）")
    linked.add_argument("--method", choices=("browser", "existing_auth", "gh_login", "later"), help="つなぎ方。省略すると4つの選択肢を示す")
    linked.add_argument("--check", action="store_true", help="`gh auth status`・リモートへの到達・push権限・Pagesの有効を、読み取りだけで確認する（結果は保存しない）")
    ids = commands.add_parser("store-ids", help="ストアにアプリを作った後に分かるIDを、登録済みのプロファイルへ足す（秘密情報は扱わない）")
    ids.add_argument("app", help="アプリID（プロファイルのid）")
    ids.add_argument("--values-json", help="対象ストアごとのIDをJSONで指定。省略すると不足項目と確認場所を表示")
    local = commands.add_parser("build-settings", help="ビルドの設定をアプリのソースから読み取り、足りない分だけ登録する（ビルドはしない）")
    local.add_argument("app", help="アプリID（プロファイルのid）")
    local.add_argument("--values-json", help="自動で決まらない項目を対象ストアごとに指定（例 '{\"android\": {\"gradle_task\": \":app:bundleRelease\"}}'）")
    local.add_argument("--certificate-of", type=Path, help="署名済みAABの証明書のSHA-256を表示するだけで、登録はしない")
    api = commands.add_parser("play-api", help="Google Playの下書きと更新版の審査送信をPlay APIで行うかを、登録済みアプリに設定する")
    api.add_argument("app", help="アプリID（プロファイルのid）")
    api.add_argument("--set", choices=("on", "off"), help="省略すると現在の設定だけ表示")
    langs = commands.add_parser("locales", help="登録済みアプリの掲載言語を表示し、後から足す・外す（言語コードは各ストアの書き方に直して保存する。掲載文や画像は作らず、ストアにも送らない）")
    langs.add_argument("app", help="アプリID（プロファイルのid）")
    langs.add_argument("--platform", choices=("android", "ios", "macos"), help="この対象だけを変える。省略すると、そのアプリの全対象")
    langs.add_argument("--add", action="append", default=[], metavar="言語", help="足す言語（ja・en-US・ja-JP など、どちらのストアの書き方でもよい）。複数回指定可")
    langs.add_argument("--remove", action="append", default=[], metavar="言語", help="外す言語。複数回指定可。先頭（既定の言語）は外せない")
    kind = commands.add_parser("play-account", help="Google Playの開発者アカウントの種類（個人・組織）を登録済みアプリに足し、組織限定の申告との突き合わせを表示する")
    kind.add_argument("app", help="アプリID（プロファイルのid）")
    kind.add_argument("--set", choices=("none", "organization", "personal"), help="種類を保存する。省略すると現在の登録と判定だけ表示")
    kickoff = commands.add_parser("kickoff", help="確認した対象版の開始時質問をまとめて表示する")
    kickoff.add_argument("ids", nargs="+", metavar="ID")
    kickoff.add_argument("--store", action="store_true", help="確認済みの対象だけストアAPIで読み取り照会する")
    receipt = commands.add_parser("import-qa")
    receipt.add_argument("id")
    receipt.add_argument("file", type=Path)
    precheck = commands.add_parser("preflight", help="配布設定を診断し、初回に必要な確認を表示する")
    precheck.add_argument("id")
    precheck.add_argument("--store", action="store_true", help="対象ストアを読み取り照会する")
    plan_upload = commands.add_parser("upload-plan", help="ストア画面へ渡すファイルの大きさと場所を点検し、ブラウザで渡せないときの手動手順を表示する（--stage-dir を付けたときだけコピーし、それ以外は読み取りだけ）")
    plan_upload.add_argument("id")
    plan_upload.add_argument("--file", action="append", help="点検するファイル（複数可）。省略すると登録済みの成果物")
    plan_upload.add_argument("--readable-root", action="append", help="ブラウザ操作が読める作業フォルダ（複数可）。省略すると未確認として扱う")
    plan_upload.add_argument("--stage-dir", help="鍵以外のファイルを読めるフォルダへコピーする（10MB以上の問題は解決しない）")
    shelve = commands.add_parser("archive", help="版や案件を一覧（list・resume）から外す。--restore で戻せる。--delete は計画の表示だけで、--confirm-delete に同じIDを渡したときだけ台帳から消す")
    shelve.add_argument("id", help="版のID。--app を付けるとアプリIDとして、そのアプリの全版を対象にする")
    shelve.add_argument("--app", action="store_true", help="idをアプリIDとして扱い、そのアプリの全版を対象にする")
    shelve.add_argument("--restore", action="store_true", help="アーカイブを解除して一覧へ戻す")
    shelve.add_argument("--delete", action="store_true", help="台帳から完全に削除する計画を表示する（確認なしでは何も消さない）")
    shelve.add_argument("--confirm-delete", help="--delete と同じIDを渡したときだけ、版の記録と証跡を台帳から消す（元に戻せない）")
    resume = commands.add_parser("resume", help="進捗を照合して、続けられる作業と待機条件を表示する")
    resume.add_argument("id", nargs="?")
    resume.add_argument("--phase", choices=("test", "production"))
    resume.add_argument("--prepare", action="store_true", help="未確認・再確認のソース、原稿とアプリ固有の配布設定を検査する")
    resume.add_argument("--run", action="store_true", help="待機と独立した監査、登録済みQA、ローカル準備を実行する")
    resume.add_argument("--apply-drafts", action="store_true", help="指定した1案件のストア下書きを照合・更新する（--run --store と併用）")
    resume.add_argument("--build-missing", action="store_true", help="指定した1案件に成果物がなければローカルビルドする（--run と併用）")
    resume.add_argument("--upload-build", action="store_true", help="指定した1案件のAppleビルドを投入・紐づけ照合する（--run --store と併用）")
    resume.add_argument("--submit", action="store_true", help="保存済みの承認が現在の内容と一致するときだけ審査へ送信する（--run --store と併用）。公開はしない")
    resume.add_argument("--store", action="store_true", help="対象ストアを読み取り照会する")
    resume.add_argument("--device", help="保存する端末の表示名。テスト計画の端末名と同じ名前を使う")
    resume.add_argument("--device-id", help="adbまたはdevicectlで指定する端末ID")
    identity = commands.add_parser("record-readback", help="公式画面・端末・起動中アプリで見た版とビルドを記録する")
    identity.add_argument("id")
    identity.add_argument("surface", choices=("test_store", "production_store", "device", "running_app"))
    identity.add_argument("--version", required=True)
    identity.add_argument("--build", required=True)
    identity.add_argument("--device")
    identity.add_argument("--note")
    identity.add_argument("--state")
    identity.add_argument("--source", help="管理画面のURL")
    review = commands.add_parser("review-finding", help="署名済み成果物の根拠で監査指摘を個別に判定する")
    review.add_argument("id")
    review.add_argument("finding")
    review.add_argument("--outcome", choices=("not_applicable", "verified_fixed", "confirmed_issue"), required=True)
    review.add_argument("--note", required=True)
    review.add_argument("--evidence", required=True)
    conditions = commands.add_parser("record-store-conditions", help="管理画面で実際に取得した条件を保存する")
    conditions.add_argument("id")
    conditions.add_argument("--values-json", required=True)
    conditions.add_argument("--source", required=True)
    states = commands.add_parser("record-store-state", help="管理画面で済ませた作業（掲載文・申告・版の状態など）を、画面で読み戻した結果として項目ごとに台帳へ取り込む。項目を省くと取り込み済みを表示する")
    states.add_argument("id")
    states.add_argument("item", nargs="?", help="項目名（listing_text / tester_list / data_safety / age_rating / advertising / health_apps / release など）")
    states.add_argument("--value", help="画面で読み戻した状態（申告は complete / draft / pending / not_applicable / unknown。listing_text は、保存して審査へ送った結果待ちに in_review も使える。tester_list は、割り当て済みが complete で、件数は --note に書く。release は draft / in_review / approved / published / rejected）")
    states.add_argument("--source", help="読み戻した管理画面のURL")
    states.add_argument("--note", help="画面で何を確認したか（連絡先・URL・認証情報は書かない）")
    states.add_argument("--version", help="release のとき: 画面で見た版")
    states.add_argument("--build", help="release のとき: 画面で見たビルド")
    packet = commands.add_parser("approval-packet", help="対象版の承認用確認票を作る（本番・テストトラックとも）")
    packet.add_argument("id")
    packet.add_argument("--action", choices=("submit", "publish"), default="submit")
    packet.add_argument("--baseline", action="store_true", help="現在の確認票を差分比較用に保存する")
    commands.add_parser("test-status", help="対象版のテストの記録を表示する").add_argument("id")
    commands.add_parser("review-contact", help="審査連絡先を環境変数からAppleの下書きへ保存する").add_argument("id")
    commands.add_parser("review-signin", help="審査用ログインの要否と審査用アカウントを環境変数からAppleの下書きへ保存する").add_argument("id")
    safety = commands.add_parser("data-safety", help="Play ConsoleのCSV形式のData safety回答を検査し、--sendでPlayへ送る")
    safety.add_argument("id")
    safety.add_argument("--send", action="store_true", help="検査のあと Play へ送る（フォームの回答を置き換える）")
    commands.add_parser("play-script", help="APIのないPlayの申告を、保存済みの回答からブラウザ入力の台本にする").add_argument("id")
    done = commands.add_parser("record-screen", help="play-script の画面を入力して確認したことを記録する")
    done.add_argument("id")
    done.add_argument("--screen", required=True)
    done.add_argument("--note", required=True, help="画面で何を確認したか（認証情報や連絡先は書かない）")
    commands.add_parser("suggest-answers", help="ソースから申告の下書きを根拠つきで出す（保存しない）").add_argument("id")
    commands.add_parser("product-script", help="課金商品を、保存済みの回答と原稿からストア画面の入力台本にする").add_argument("id")
    commands.add_parser("review-notes", help="掲載原稿フォルダの審査メモをAppleの下書きへ保存する").add_argument("id")
    commands.add_parser("apple-declarations", help="年齢制限と輸出コンプライアンスの回答をAppleへ保存する").add_argument("id")
    commands.add_parser("review-watch", help="Appleの審査状態を読み取り、前回からの変化を表示する（定期実行できる）").add_argument("id")
    results = commands.add_parser("apple-results", help="Appleのビルド処理と審査の結果を読み取り、証跡に記録する（読み取りのみ）")
    results.add_argument("id")
    results.add_argument("--phase", choices=("test", "production"), help="省略時は本番トラックなら production、それ以外は test")
    results.add_argument("--wait", type=int, default=0,
                         help=f"処理中のあいだ1分ごとに読み直す上限の秒数（0〜{APPLE_WAIT_LIMIT}。0は1回だけ読む）")
    rejection = commands.add_parser("record-rejection", help="差し戻しで指摘された番号を記録し、該当する修正案を表示する")
    rejection.add_argument("id")
    rejection.add_argument("--guideline", help="例　2.1 や 5.1.1")
    rejection.add_argument("--fixed", help="直した内容。記録すると、下書きの保存と再提出の準備へ進める（送信はしない）")
    rejection.add_argument("--note", default="", help="Resolution Centerの要点（任意）")
    invite = commands.add_parser("test-link", help="対象版のテスト参加リンクを記録する")
    invite.add_argument("id")
    link_action = invite.add_mutually_exclusive_group(required=True)
    link_action.add_argument("--url")
    link_action.add_argument("--clear", action="store_true")
    qa_gap = commands.add_parser("defer-test-qa", help="未実施の追加QAに残るリスクと本人判断を記録する")
    qa_gap.add_argument("id")
    qa_gap.add_argument("--device", required=True)
    qa_gap.add_argument("--operation", required=True)
    qa_gap.add_argument("--note", required=True)
    observation = commands.add_parser("record-test", help="テスト配信・端末の確認結果を記録する")
    observation.add_argument("id")
    observation.add_argument("stage", choices=TEST_STAGES)
    observation.add_argument("--outcome", required=True, choices=("pass", "blocked", "waiting"))
    observation.add_argument("--source", required=True, choices=("store", "device", "tester"))
    observation.add_argument("--note", required=True)
    observation.add_argument("--device")
    observation.add_argument("--os")
    observation.add_argument("--operation")
    observation.add_argument("--severity", choices=("critical", "high", "medium"))
    observation.add_argument("--version")
    observation.add_argument("--build")
    observation.add_argument("--build-source", choices=("device", "tester", "store"))
    standing_parser = commands.add_parser("standing-approval", help="版ごとの承認なしで審査へ送信する事前承認を表示・設定・取り消す"
                                          "（App Storeの手動公開だけ。既定はオフ。公開は含まない）")
    standing_parser.add_argument("id")
    standing_choice = standing_parser.add_mutually_exclusive_group()
    standing_choice.add_argument("--grant", metavar="CONFIRMATION", help="表示した文面と条件を本人が承認したあとに、その確認値で有効にする")
    standing_choice.add_argument("--revoke", action="store_true", help="事前承認を取り消す")
    for name in ("check", "build", "prepare", "status", "store-status", "submit", "publish", "verify-publication",
                 "attest", "qa", "capture", "review-draft", "draft", "upload-build"):
        command = commands.add_parser(name)
        command.add_argument("id", nargs="?" if name == "prepare" else None)
        if name in ("submit", "publish"):
            permission = command.add_mutually_exclusive_group()
            permission.add_argument("--approve")
            permission.add_argument("--save-approval", help="確認済みの操作を保存する。ストアには送信しない")
            permission.add_argument("--use-approval", action="store_true", help="同じ影響範囲の保存済み承認で実行する")
        if name == "draft":
            command.add_argument("--discard-edit", action="store_true",
                                 help="Google Playの未確定の編集を捨てるだけ（commitしていないので公開中の内容は変わらない）")
        if name == "attest":
            command.add_argument("check", choices=[*MANUAL, "publication", "declaration_plan"])
            command.add_argument("--outcome", default="pass", choices=("pass", "blocked"))
            command.add_argument("--note", required=True)
            command.add_argument("--region", action="append")
    return parser


def parse(argv=None, parser=None):
    """Read the command line. The worker builds the parser once and passes it in: building it takes tens of ms."""
    return (parser or build_parser()).parse_args(argv)


def import_qa(db, profile, release, path):
    receipt = read_json(path)
    fields_only(receipt, "artifact_sha256 suite run outcome")
    state, keys = snapshot(db, profile, release)
    artifact = next(item for item in state["checks"] if item["name"] == "artifact")
    if artifact["state"] != "pass" or receipt["artifact_sha256"] != artifact["sha256"]:
        raise ValueError("CIのQA結果が対象の署名済み成果物と一致しません。")
    if receipt["outcome"] not in {"pass", "blocked"} or any(
        not isinstance(receipt[key], str) or not receipt[key].strip() for key in ("suite", "run")
    ):
        raise ValueError("CIのテスト名、実行記録、結果を確認してください。")
    record(db, release, "qa", keys["qa"], receipt["outcome"],
           {"message": f"CIのQA結果を取り込みました。{receipt['suite']} · {receipt['run']}", "kind": "ci"})
    return snapshot(db, profile, release)[0]


def execute(folder, db, args, *, already_locked=False):
    command = args.command
    if command == "start" and (getattr(args, "app", None) or getattr(args, "missing", False)):
        return start_missing(folder, db, args)
    if command == "start":
        screen = getattr(args, "screen", False)
        row = db.execute("SELECT data FROM settings WHERE id = ?", (guide.DRAFT_ID,)).fetchone()
        draft = json.loads(row["data"]) if row else {"id": guide.DRAFT_ID, "answers": {}}
        if draft.get("registered") and not (args.finish or args.register):
            # A registered draft is used up: the next call starts the questions for another app.
            draft = {"id": guide.DRAFT_ID, "answers": {}}
        adopting = getattr(args, "adopt_proposal", False)
        if getattr(args, "app_id", None) is not None:
            draft = guide.choose_id(draft, args.app_id)
            save_config(db, "settings", draft)
        # 「まず登録だけ」：後で答えられる回を登録の後に回す。`--full` で、残りの回も今聞く進め方に戻す。
        pace = True if getattr(args, "quick", False) else False if getattr(args, "full", False) else None
        if pace is not None and bool(draft.get("quick")) != pace:
            draft = {**draft, "quick": pace}
            save_config(db, "settings", draft)
        if args.answers_json is not None or getattr(args, "accept_defaults", False) or adopting:
            try:
                answers = json.loads(args.answers_json) if args.answers_json is not None else {}
            except ValueError:
                raise ValueError("回答をJSONオブジェクトで指定してください。") from None
            if getattr(args, "accept_defaults", False):
                answers = {**guide.default_answers(draft), **(answers if isinstance(answers, dict) else {})}
            if adopting:
                if not isinstance(answers, dict):
                    raise ValueError("回答をJSONオブジェクトで指定してください。")
                draft = guide.adopt(draft, answers)
                save_config(db, "settings", draft)
            elif answers or args.answers_json is not None:
                draft = guide.update(draft, answers)
                save_config(db, "settings", draft)
        if args.finish:
            draft, app, target_folder, names, created = write_start_files(folder, db, draft)
            return {"start": {**guide.report(draft, screen), "state": "files_ready", "folder": str(target_folder),
                              "files": ["profile.json", *names],
                              "listing": {"folder": str(target_folder / guide.LISTING_DIR),
                                          "pack": str(target_folder / guide.PACK_DIR), "created": created,
                                          "not_covered": list(guide.NOT_COVERED)},
                              "next": "内容を確認し、問題なければ `start --register` を実行してください。"}}
        if args.register:
            app, ids = register_start(folder, db, draft)
            later = (f"後回しにした質問は `start --app {app} --missing` で答えます。"
                     if draft.get("quick") and guide.deferred(draft["answers"]) else "")
            return {"start": {**guide.report(draft, screen), "state": "registered", "releases": ids, "app": app,
                              "next": later + REGISTERED_NEXT.format(app=app)}}
        return {"start": guide.report(draft, screen)}
    if command == "go":
        return go(folder, db, args)
    if command == "update":
        return adopt_update(folder, db, args)
    if command == "tester-check":
        return {"testers": testers.check(sys.stdin.read())}
    if command == "published-check":
        return {"published_check": store_lookup.check(args.store_id, args.country, args.published_version, args.bundle,
                                                      fetch=store_lookup.fetch)}
    if command == "preview-check":
        return {"preview_check": app_preview.check(args.path, args.kind)}
    if command == "creative-check":
        return {"creative_check": creative_assets.check(args.pack)}
    if command == "device-capture":
        android = getattr(args, "platform", "ios") == "android"
        if args.device_action == "list":
            return {"device_capture": android_capture.list_devices() if android else device_capture.list_devices()}
        if args.device_action == "import":
            return {"device_capture": import_capture(db, args)}
        if android:
            android_capture.refuse_ios_options(args.relaunch, args.locale,
                                               require_system_language=getattr(args, "require_system_language", False),
                                               open_url=getattr(args, "open_url", None), open_wait=getattr(args, "open_wait", None))
            return {"device_capture": android_capture.shot(args.device, args.out, args.app, folder, ROOT, allow_physical=args.allow_physical,
                                                           language=args.language, recreate=args.recreate, wait=args.wait,
                                                           clean_status_bar=args.clean_status_bar,
                                                           drop_alpha=getattr(args, "drop_alpha", False))}
        if getattr(args, "allow_physical", False) or getattr(args, "recreate", False):
            raise ValueError("--allow-physical と --recreate は、--platform android のときだけ指定できます。")
        if getattr(args, "drop_alpha", False):
            raise ValueError("--drop-alpha は、--platform android のときだけ指定できます。iOSの画像は、`device-capture import` が"
                             "素材パックへ入れるときにアルファチャンネルを外します（全画素が不透明なときだけ）。")
        return {"device_capture": device_capture.shot(args.device, args.out, args.app, args.clean_status_bar, folder, ROOT, language=args.language, relaunch=args.relaunch, locale=args.locale, wait=args.wait, require_system_language=getattr(args, "require_system_language", False), open_url=getattr(args, "open_url", None), open_wait=getattr(args, "open_wait", None))}
    if command == "screenshot-compose":
        release = fetch(db, "releases", args.id)
        target = fetch(db, "profiles", release["app"])["targets"][release["platform"]]
        if args.compose_action == "feature":
            return {"screenshot_compose": feature_composer.run(args.id, target["platform"], target["locales"], release.get("metadata"),
                                                               args.template, args.out, folder, locale=args.locale, icon=args.icon,
                                                               font=args.font)}
        return {"screenshot_compose": composer.run(args.id, target["platform"], target["locales"], release.get("metadata"),
                                                   args.source, args.template, args.out, folder, locale=args.locale,
                                                   locale_map=args.locale_map, pick=args.pick, size=args.size, font=args.font)}
    if command == "pages-check":
        if not args.repo and not args.url:
            raise ValueError("--repo か --url を指定してください。")
        if args.repo and not Path(args.repo).expanduser().is_dir():
            raise ValueError("アプリのフォルダを確認してください。")
        return {"pages_check": pages.check(Path(args.repo).expanduser() if args.repo else None, args.url)}
    if command == "pages-connect":
        repo = Path(args.repo).expanduser() if args.repo else None
        if repo and not repo.is_dir():
            raise ValueError("アプリのフォルダを確認してください。")
        result = pages.connection({"pages_connect": args.method} if args.method else {}, repo)
        if not args.method:
            result["choices"] = [{"value": key, "label": label} for key, label in pages.CONNECT]
            result["ask"] = "接続の仕方はあなたが選びます。選んだら `--method <値>` を付けて、もう一度実行してください。"
        if args.check:
            if not repo:
                raise ValueError("--check には --repo が必要です。")
            result["check"] = pages.connection_check(repo)
        return {"pages_connect": result}
    if command == "store-ids":
        with lock(folder / (args.app + ".lock")):
            profile = fetch(db, "profiles", args.app)
            if args.values_json is None:
                return {"store_ids": {"app": args.app, "platforms": guide.id_guide(profile)}}
            try:
                values = json.loads(args.values_json)
            except ValueError:
                raise ValueError("値をJSONオブジェクトで指定してください。") from None
            updated = guide.apply_ids(profile, values)
            updated, carried = save_targets(folder, db, args.app, profile, updated)
            return {"store_ids": {"app": args.app, "platforms": guide.id_guide(updated), "releases_updated": carried,
                                  "next": "`preflight <ID>` で、残りの不足項目を確認してください。"}}
    if command == "build-settings":
        if args.certificate_of:
            target = fetch(db, "profiles", args.app)["targets"].get("android")
            path = args.certificate_of.expanduser()
            if not target or path.suffix != ".aab" or not path.is_file():
                raise ValueError("Androidの対象があるアプリと、署名済みのAABを指定してください。")
            found = sorted(aab_certificates(path, resolve_jdk(target)))
            return {"certificate": {"sha256": found, "next": (
                "この値を本人に見せ、自分のアップロード鍵のものだと確かめてから store-ids の signer_sha256 に登録してください。" if len(found) == 1
                else "証明書を1つに決められません。登録せずに、署名の手順を確認してください。")}}
        given = None
        if args.values_json is not None:
            try:
                given = json.loads(args.values_json)
            except ValueError:
                raise ValueError("値をJSONオブジェクトで指定してください。") from None
        return {"build_settings": fill_build_settings(folder, db, args.app, given=given)}
    if command == "locales":
        with lock(folder / (args.app + ".lock")):
            profile = fetch(db, "profiles", args.app)
            updated = json.loads(json.dumps(profile))
            changes = locale_edit.apply(updated["targets"], args.platform, args.add, args.remove)
            carried = replace_profile(db, args.app, profile, updated) if changes else []
            return {"locales": {"app": args.app, "targets": {name: target["locales"] for name, target in updated["targets"].items()},
                                "changes": changes, "releases_updated": carried,
                                "next": "足した言語の掲載文は listing/<platform>/<言語>/ に置きます。`resume <ID>` が、フォルダと登録の食い違いを locale_warnings に出します。"
                                if changes else "--add <言語> で足し、--remove <言語> で外します。"}}
    if command == "play-account":
        with lock(folder / (args.app + ".lock")):
            profile = fetch(db, "profiles", args.app)
            target = profile["targets"].get("android")
            if not target:
                raise ValueError("このアプリにはAndroidの対象がありません。")
            if args.set:
                target["play_account"] = args.set
                save_config(db, "profiles", profile)
            declared = (target.get("declarations") or {}).get("regulated")
            return {"play_account": {"app": args.app, "account": target.get("play_account", "unknown"),
                                     "regulated": declared, "assessment": play_account.assess(target.get("play_account"), declared),
                                     "note": "申告の回答はプロファイルの初期回答です。版ごとの回答は `resume <ID>` と `play-script <ID>` が照合します。",
                                     "source": play_account.PAGE}}
    if command == "play-api":
        with lock(folder / (args.app + ".lock")):
            profile = fetch(db, "profiles", args.app)
            target = profile["targets"].get("android")
            if not target:
                raise ValueError("このアプリにはAndroidの対象がありません。")
            if args.set:
                target["play_staging"] = args.set == "on"
                save_config(db, "profiles", profile)
            return {"play_api": {"app": args.app, "enabled": bool(target.get("play_staging")),
                                 "note": "オンにすると、テストの下書きと、公開済みアプリの更新版の下書き・審査送信をPlay APIで行います。"
                                         "審査送信には版ごとの本人の承認が必要です。初回の公開はPlay Consoleで行います。"}}
    if command == "fix-plan":
        if bool(args.id) == bool(args.repo):
            raise ValueError("対象版のIDか --repo のどちらか一つを指定してください。")
        repo = Path(profile_repo(db, args.id)) if args.id else args.repo.expanduser().resolve()
        if not repo.is_dir():
            raise ValueError("リポジトリの場所を確認してください。")
        return {"fix_plan": {"repo": str(repo), "applied": False, "proposals": fixplan.proposals(repo)}}
    if command == "doctor":
        if args.id:
            release = fetch(db, "releases", args.id)
            profile = fetch(db, "profiles", release["app"])
            target = profile["targets"][release["platform"]]
            return {"doctor": {"platforms": [release["platform"]], "checks": tool_checks(
                [release["platform"]], target, profile["targets"], repo=profile["repo"])}}
        if not args.platform:
            raise ValueError("対象版のIDか --platform（ios・android・macos、複数可）を指定してください。")
        return {"doctor": {"platforms": sorted(set(args.platform)), "checks": tool_checks(args.platform)}}
    if command == "kickoff":
        # Resolve the entire selection before any network activity.
        selected = [fetch(db, "releases", identifier) for identifier in dict.fromkeys(args.ids)]
        batch = []
        for release in selected:
            identifier = release["id"]
            profile = fetch(db, "profiles", release["app"])
            if not registration_matches(release, profile["targets"][release["platform"]]):
                batch.append({"id": identifier, "platform": release["platform"], "open_questions": [],
                              "preflight": {"error": REGISTRATION_CHANGED}})
                continue
            extra = {}
            if args.store:
                try:
                    extra["preflight"] = execute(folder, db, argparse.Namespace(command="preflight", id=identifier, store=True))["preflight"]
                except (ValueError, OSError, subprocess.TimeoutExpired):
                    extra["preflight"] = {"error": "事前確認を完了できません。対象アプリの登録と接続を確認してください。"}
            current = execute(folder, db, argparse.Namespace(command="intake", id=identifier, answers_json=None, revision=None))
            target = profile["targets"][release["platform"]]
            batch.append({"id": identifier, "platform": release["platform"], **current,
                          "open_questions": open_questions(current["intake"]), **extra,
                          "lead_times": lead_times(release["platform"], saved_conditions(db, target, release)),
                          **({"update": update_report(db, profile, release)} if release.get("update") else {})})
        return {"platforms": sorted({release["platform"] for release in selected}), "releases": batch}
    if command == "resume":
        if (getattr(args, "apply_drafts", False) or getattr(args, "upload_build", False)
                or getattr(args, "submit", False)) and (not args.id or not args.run or not args.store):
            raise ValueError("下書き更新・ビルド投入・審査送信には対象版と --run --store を指定してください。")
        if getattr(args, "build_missing", False) and (not args.id or not args.run):
            raise ValueError("ビルドには対象版と --run を指定してください。")
        if bool(args.device) != bool(args.device_id) or (args.device and not args.id):
            raise ValueError("端末を照合する場合は、対象版、端末名と端末IDを指定してください。")
        if not args.id:
            batch = []
            for row in list(db.execute("SELECT id FROM releases WHERE COALESCE(json_extract(data,'$.archived'),0)=0 ORDER BY id")):
                try:
                    batch.append(execute(folder, db, argparse.Namespace(**{**vars(args), "id": row["id"]}))["resume"])
                except (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.TimeoutExpired) as exc:
                    message = str(exc) if isinstance(exc, ValueError) else "案件の登録・設定を確認してください。"
                    batch.append({"id": row["id"], "state": "unconfirmed", "message": message})
            pending = db.execute("SELECT data FROM settings WHERE id = ?", (guide.DRAFT_ID,)).fetchone()
            draft = json.loads(pending["data"]) if pending else {}
            return {"releases": batch, **({"start": "初回ガイドが途中です。`start` で続きから答えられます。"}
                                          if draft and not draft.get("registered") else {})}
    if command == "archive":
        return archive_releases(folder, db, args)
    if command == "migrate":
        return {"imported": migrate(db, folder / "delivery-workspace.json")}
    if command == "list":
        result = list_releases(db, folder)
        try:
            added = migrate(db, folder / "delivery-workspace.json")
            return list_releases(db, folder) if added else result
        except (ValueError, KeyError, TypeError, OSError):
            return {**result, "migration_error": "既存Mac案件の読み込みに失敗しました。Mac App Store画面から確認してください。"}
    if command == "legacy":
        return fetch(db, "legacy_mac", args.legacy_id)
    if command == "defaults":
        if args.regions:
            save_config(db, "settings", {"id": "release_defaults",
                                         "regions": WORLDWIDE if args.regions == WORLDWIDE else None})
        return {"defaults": {"regions": release_defaults(db)}}
    if command == "register":
        profile = profile_from(args.file.resolve())
        with lock(folder / (profile["id"] + ".lock")):
            row = db.execute("SELECT data FROM profiles WHERE id=?", (profile["id"],)).fetchone()
            if row and another_app(json.loads(row["data"]), profile, strict=False):
                raise ValueError(f"アプリID「{profile['id']}」は、フォルダもBundle IDも違う別のアプリがすでに使っています。"
                                 "上書きしないよう止めました。設定ファイルの id を別の値にしてください。")
            for platform, target in profile["targets"].items():
                if row and (old := json.loads(row["data"])["targets"].get(platform)):
                    link_filled_ids(old, target)
            save_config(db, "profiles", profile)
        return {"app": profile["id"]}
    if command == "release":
        source = args.file.resolve()
        value = read_json(source)
        supplied = set(value)
        profile = fetch(db, "profiles", value["app"])
        with lock(folder / (profile["id"] + ".lock")):
            profile = fetch(db, "profiles", profile["id"])
            release = release_from(source, profile, value)
            previous_row = db.execute("SELECT data FROM releases WHERE id=?", (release["id"],)).fetchone()
            previous = json.loads(previous_row["data"]) if previous_row else None
            target = profile["targets"][release["platform"]]
            identity = intake_identity(target)
            if previous and previous.get("registration_identity", previous.get("intake", {}).get("identity", identity)) == identity:
                preserve = {"price", "first", "purchases", "publication", "test_plan"} - supplied
                if not supplied & {"regions", "region_scope", "region_excludes"}:
                    preserve.update(("regions", "region_scope", "region_excludes"))
                preserve.update({"intake", "qa_gaps", "archived"} | ({"update"} - supplied))
                release.update({key: previous[key] for key in preserve if key in previous})
            elif not supplied & {"regions", "region_scope"} and release["track"] == "production" and release_defaults(db) == WORLDWIDE:
                release["region_scope"] = WORLDWIDE
            release["registration_identity"] = identity
            # When the version was first registered: a store reading taken before it says nothing about this version.
            release["registered_at"] = (previous or {}).get("registered_at") or now()
            save_config(db, "releases", release)
        target = profile["targets"][release["platform"]]
        return {"id": release["id"], "intake": checklist(release, target),
                "environment": environment_checks(folder, profile, target, release),
                **version_warnings(profile, release)}
    if command == "prepare" and not args.id:
        batch = []
        for row in list(db.execute("SELECT id FROM releases WHERE COALESCE(json_extract(data,'$.archived'),0)=0 ORDER BY id")):
            try:
                batch.append({"id": row["id"], "result": execute(folder, db, argparse.Namespace(command="prepare", id=row["id"]))})
            except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
                batch.append({"id": row["id"], "error": str(exc)})
        return {"releases": batch}
    release = fetch(db, "releases", args.id)
    profile = fetch(db, "profiles", release["app"])
    if command == "test-status":
        result = testing_section(db, profile["targets"][release["platform"]], release)
        if not result:
            raise ValueError("iOSのTestFlight案件またはGoogle Playのテストトラック案件を選んでください。")
        return result
    if command == "status":
        return snapshot(db, profile, release, memo={})[0]
    if command == "upload-plan":
        return {"upload_plan": upload_plan(release, args.file, args.readable_root, args.stage_dir)}
    if command == "apple-results":
        # 読み取りだけで、待つ間に他の作業を止めないよう、案件のロックは取らない。
        return {"apple_results": read_apple_results(db, profile, release, args.phase, args.wait)}
    if command == "update-status":
        if not release.get("update"):
            raise ValueError("公開中アプリの更新として登録した版を指定してください（`update`）。")
        return {"update": update_report(db, profile, release)}
    with (nullcontext() if already_locked else lock(folder / (profile["id"] + ".lock"))):
        release = fetch(db, "releases", args.id)
        profile = fetch(db, "profiles", release["app"])
        target = profile["targets"][release["platform"]]
        if not registration_matches(release, target):
            if command == "intake" and args.answers_json is None and not getattr(args, "reuse", None):
                return {"intake": checklist(release, target), "store_conditions": conditions_report(release, {}), "error": REGISTRATION_CHANGED}
            if command != "preflight" or args.store:
                raise ValueError(REGISTRATION_CHANGED)
        if command == "update-record":
            return record_update(db, profile, release, args)
        if command == "resume":
            return resume_release(db, profile, release, args, folder)
        if command == "approval-packet":
            return approval_packet(db, profile, release, args.action, args.baseline)
        if command == "record-readback":
            return {"readbacks": record_identity(db, target, release, args),
                    **version_warnings(profile, release, args.version)}
        if command == "review-finding":
            return review_finding(db, profile, release, args)
        if command == "record-store-state":
            if args.item and storestate.canonical(args.item) == storestate.RELEASE and not (args.version and args.build):
                raise ValueError("release は画面で見た --version と --build も指定してください。")
            return record_store_state(db, target, release, args)
        if command == "record-store-conditions":
            return {"store_conditions": conditions_report(release, save_conditions(db, target, release, args))}
        if command == "preflight":
            return preflight(db, profile, release, args.store, folder)
        if command == "intake":
            report = checklist(release, target)
            reuse_from = getattr(args, "reuse_from", None)
            reuse = getattr(args, "reuse", None)
            if bool(reuse_from) != bool(reuse):
                raise ValueError("引継ぎ元と引き継ぐ項目を両方指定してください。")
            if args.answers_json is None and not reuse:
                conditions = saved_conditions(db, target, release)
                return {"intake": observed_intake(release, target, conditions), "store_conditions": conditions_report(release, conditions),
                        **account_field(release, target)}
            if args.revision is not None and args.revision != report["revision"]:
                raise ValueError("確認リストが更新されました。対象版を開き直し、差分を確認してください。")
            try:
                answers = json.loads(args.answers_json) if args.answers_json is not None else {}
            except ValueError:
                raise ValueError("回答をJSONオブジェクトで指定してください。") from None
            inherited = {}
            if reuse:
                previous = fetch(db, "releases", reuse_from)
                if (previous["id"] == release["id"] or any(previous[key] != release[key] for key in ("app", "platform", "track"))
                        or previous.get("intake", {}).get("identity") != intake_identity(target)):
                    raise ValueError("同じアプリ・同じストア登録・同じトラックの確認済み方針を指定してください。")
                fields = {item["key"]: item for item in checklist(previous, target)["fields"]}
                if (not isinstance(answers, dict) or set(reuse) & answers.keys() or set(reuse) - REUSABLE
                        or any(fields.get(key, {}).get("state") != "saved" for key in reuse)):
                    raise ValueError("確認済みの項目を、今回の回答と重複しないよう指定してください。")
                inherited = {key: fields[key]["value"] for key in reuse}
            save_answers(release, target, {**inherited, **answers} if inherited else answers, now())
            release["intake"]["reused_from"].update({key: reuse_from for key in inherited})
            save_config(db, "releases", release)
            request = argparse.Namespace(phase=None, prepare=True, store=False, device=None)
            result = resume_release(db, profile, release, request, folder, inspect_devices=False)
            return {"intake": checklist(release, target), **account_field(release, target), **result}
        if command == "review-contact":
            from stores import Apple, review_contact_from_env
            if release["platform"] not in ("ios", "macos") or release["track"] != "production":
                raise ValueError("Appleの本番トラックの対象版を選んでください。")
            contact = review_contact_from_env()
            return Apple(target).sync_review_contact(release, contact)
        if command == "review-signin":
            from stores import Apple, review_signin_from_env
            if release["track"] != "production":
                raise ValueError("本番トラックの対象版を選んでください。")
            required = review_access(release, target)
            if required is None:
                raise ValueError("審査にログインが要るかが未定です。申告の「審査での特別なアクセス」を intake で決めてください。")
            if release["platform"] == "android":
                return {"state": "browser" if required else "not_required", "source": PLAY_SIGNIN_SOURCE,
                        "steps": list(PLAY_SIGNIN_STEPS) if required else
                        ["Play Console の App content > App access で、すべての機能を制限なく使える旨を選ぶ。"]}
            return Apple(target).sync_review_signin(release, required, review_signin_from_env() if required else None)
        if command == "data-safety":
            from stores import PLAY_SAFETY_FILE, Google, play_safety_labels
            if release["platform"] != "android":
                raise ValueError("Google Playの対象版を選んでください。")
            if not release.get("metadata"):
                raise ValueError(NO_LISTING)
            labels, counts = play_safety_labels(release["metadata"])
            report = {"file": PLAY_SAFETY_FILE, **counts, "source": PLAY_SAFETY_SOURCE}
            if not args.send:
                return {"state": "checked", **report,
                        "next": "--send を付けると Play のData safetyの回答をこのCSVで置き換えます。読み戻しはできません。"}
            return {**Google(target).send_safety_labels(labels), **report,
                    "next": "Play Console の App content > Data safety で内容と提出状態を確認してください。"}
        if command == "suggest-answers":
            health = health_terms.report(profile["repo"])
            suggested = suggestions(profile["repo"])
            # Both the health words and the suggested `regulated` codes (VPN, background location...) are weighed
            # against the account kind: a personal account with an organization-only code is named now, as a candidate.
            codes = [*(["medical"] if any(item["org_only"] for item in health["candidates"]) else []),
                     *(code for row in suggested if row["key"] == "regulated" for code in row["value"].split(",") if code)]
            account = (play_account.assess(target.get("play_account"), ",".join(dict.fromkeys(codes)) or None)
                       if release["platform"] == "android" else {"state": "ok"})
            return {"suggestions": suggested, "health_candidates": health,
                    "dependencies": dependencies.scan(profile["repo"], release["platform"]),
                    **({"play_account_restriction": {**account, "message": "（候補に基づく参考）" + account["message"]}} if account["state"] != "ok" else {}),
                    "rule": "根拠を本人と確認してから `intake` で保存する。見つからないことは「なし」の根拠にしない。"}
        if command in ("play-script", "record-screen"):
            if release["platform"] != "android":
                raise ValueError("Google Playの対象版を選んでください。")
            values = {item["key"]: item["value"] for item in checklist(release, target)["fields"]}
            for key, value in (target.get("declarations") or {}).items():
                values.setdefault(key, value)
            values["play_account"] = target.get("play_account")
            screens = play_console_script(values, release, *play_listing_urls(release, target),
                                          findings=dependencies.scan(profile["repo"]))
            restriction = account_restriction(release, target)
            marks = {item["screen"]: fingerprint([readback_scope(target), item["enter"]]) for item in screens}
            if command == "record-screen":
                note = args.note.strip()
                if args.screen not in marks or not note or privacy_text.kinds(note):
                    raise ValueError("台本にある画面名と、連絡先を含まない確認内容を指定してください。")
                record(db, release, "screen-" + args.screen, "", "recorded",
                       {"note": note, "mark": marks[args.screen]})
            for item in screens:
                row = db.execute("SELECT data,time FROM evidence WHERE release=? AND name=?",
                                 (release["id"], "screen-" + item["screen"])).fetchone()
                saved = json.loads(row["data"]) if row else None
                # 操作者の記録であって、ストアからの読み戻しではない。入力する値が変われば古くなる。
                item["recorded"] = {"state": "recorded" if saved["mark"] == marks[item["screen"]] else "stale",
                                    "note": saved["note"], "time": row["time"]} if saved else None
            return {"screens": screens, **account_field(release, target),
                    **({"stop": restriction["message"]} if restriction and restriction["state"] == "blocked" else {}),
                    "rule": "画面を公式ページと照合し、違う場合は止めて報告する。保存後に readback を確認するまで完了にしない。"
                            "申告の同意と審査への送信は本人が行う。"}
        if command == "product-script":
            return catalog.script(release, target)
        if command == "pages-draft":
            values = {item["key"]: item["value"] for item in checklist(release, target)["fields"]}
            for key, value in (target.get("declarations") or {}).items():
                values.setdefault(key, value)
            if values.get("purchases") not in ("yes", "no") and (known := app_purchases(db, release, target)) is not None:
                # A test release is not asked about purchases: the policy covers the app, so the production answer is used.
                values["purchases"] = "yes" if known else "no"
            return {"pages_draft": policy_pages.draft(profile["name"], values, target, profile["repo"], args.out,
                                                      folder, ROOT, approved=args.approved)}
        if command == "review-notes":
            from stores import Apple, review_notes_from_pack
            if release["platform"] not in ("ios", "macos") or release["track"] != "production":
                raise ValueError("Appleの本番トラックの対象版を選んでください。")
            return Apple(target).sync_review_notes(release, review_notes_from_pack(release))
        if command == "review-watch":
            from stores import Apple
            if release["platform"] not in ("ios", "macos") or release["track"] != "production":
                raise ValueError("Appleの本番トラックの対象版を選んでください。")
            return review_watch(db, release, Apple(target))
        if command == "record-rejection":
            if args.guideline is None and args.fixed is None:
                raise ValueError("--guideline（指摘番号）か --fixed（直した内容）を指定してください。")
            noted = record_rejection(db, release, args.guideline, args.note) if args.guideline is not None else {}
            return {**noted, **(record_rejection_fix(db, target, release, args.fixed) if args.fixed is not None else {})}
        if command == "apple-declarations":
            from stores import Apple
            if release["platform"] not in ("ios", "macos") or release["track"] != "production":
                raise ValueError("Appleの本番トラックの対象版を選んでください。")
            answers, reasons = apple_answers(release, target)
            if not answers:
                raise ValueError("\n".join(reasons.values()))
            adapter, result = Apple(target), {}
            if "ageRating" in answers:
                result["age_rating"] = adapter.sync_age_rating(release, answers["ageRating"])
            if "usesNonExemptEncryption" in answers:
                result["export_compliance"] = adapter.sync_build_encryption(release, answers["usesNonExemptEncryption"])
            return {**result, **({"skipped": [skipped(name, reason) for name, reason in reasons.items()]} if reasons else {})}
        if command == "defer-test-qa":
            return {"testing": record_qa_gap(db, target, release, args)}
        if command in ("test-link", "record-test"):
            scope = testing_scope(target, release)
            if scope is None:
                raise ValueError("iOSのTestFlight案件またはGoogle Playのテストトラック案件を選んでください。")
            if command == "test-link":
                url = None if args.clear else validate_invite(args.url, target, release["track"])
                record(db, release, "test-invite", scope, "pass", {"message": "", "url": url})
            else:
                conflict = None
                if args.stage == "qa" and (args.outcome == "pass" or getattr(args, "severity", None)):
                    readbacks = saved_readbacks(db, target, release, include_history=False)
                    alias = (args.device or "").strip()
                    receipts = [readbacks[key].get(alias, {}) for key in ("devices", "running_apps")]
                    if any(receipt.get("outcome") in {"mismatch", "not_installed"} for receipt in receipts):
                        raise ValueError("端末と起動中アプリの版を対象ビルドに揃え、改めて照合してください。")
                    conflict = readbacks["identity_conflicts"].get(alias)
                save_observation(db, release, scope, args, now(), after_conflict=conflict)
            testing = testing_status(db, target, release, scope)
            return {"testing": testing, "test_workflow": decorate_steps(release, {"app": profile["name"]}, "test",
                    test_steps(release, testing, saved_readbacks(db, target, release), checklist(release, target)))}
        if command in ("check", "prepare"):
            audit(db, profile, release, folder)
            return snapshot(db, profile, release)[0]
        if command == "build":
            return build(db, profile, release, folder)
        if command == "standing-approval":
            return {"standing_approval": standing_approval(db, target, release, args.grant, args.revoke)}
        if command == "attest":
            return attest(db, profile, release, args)
        if command == "verify-publication":
            return verify_publication(db, profile, release)
        if command == "import-qa":
            return import_qa(db, profile, release, args.file)
        if command in ("qa", "capture"):
            argv = target.get(command + "_command")
            if not argv:
                raise ValueError("アプリの実行手順を登録してください。")
            state, keys = snapshot(db, profile, release)
            if command == "qa" and next(item["state"] for item in state["checks"] if item["name"] == "artifact") != "pass":
                raise ValueError("署名済み成果物を確認してからQAを実行してください。")
            try:
                result = run(expand(argv, release), profile["repo"], timeout=7200)
            except (OSError, subprocess.TimeoutExpired):
                if command != "qa":
                    raise
                record(db, release, "qa-attempt", keys["qa"], "not_checked", {
                    "message": "QAを実行できませんでした。実行環境と登録済み手順を確認して再試行してください。",
                    "outcome": "runner_unavailable"})
                return snapshot(db, profile, release)[0]
            if command == "qa" and result.returncode:
                record(db, release, "qa-attempt", keys["qa"], "not_checked", {
                    "message": f"QAが終了コード {result.returncode} で停止しました。実行ログで環境要因とアプリの問題を切り分けてください。",
                    "outcome": "unclassified_failure", "exit_code": result.returncode})
            elif command == "qa":
                record(db, release, "qa", keys["qa"], "pass", {"message": "登録済みQAが通過しました。"})
            elif result.returncode:
                raise ValueError(f"再撮影の終了コードは {result.returncode} です。")
            return snapshot(db, profile, release)[0]
        from stores import EDITABLE, RETURNED, Apple, Google, StoreError, play_listing, play_release_notes
        state, keys = snapshot(db, profile, release)
        android = release["platform"] == "android"
        if command == "draft" and getattr(args, "discard_edit", False):
            if not android:
                raise ValueError("--discard-edit はGoogle Playの版で使います。")
            gone = discard_play_edits(db, release, Google(target))
            return {"state": "edits_discarded", "discarded": gone,
                    "note": "未確定の編集だけを捨てました。公開中の内容は変わりません。"}
        if command == "draft" and android and (
                not target.get("play_staging") or release["track"] == "production" and not play_production(target, release)):
            require_ready(state, {item["name"] for item in state["checks"]} - {"screenshots", "metadata"})
            return {"state": "console_required", "console": state["console"], "images": state["images"],
                    "metadata": release["metadata"], "bundle": target["bundle"], "track": release["track"],
                    "version": release["version"], "build": release["build"],
                    "listing": {locale: play_listing(release["metadata"], locale) for locale in target["locales"]},
                    "release_notes": {item["language"]: item["text"]
                                      for item in play_release_notes(release["metadata"], target["locales"])}}
        adapter = Google(target) if android else Apple(target)
        if command == "upload-build":
            if release["platform"] == "android":
                raise ValueError("AndroidのAABはPlay Consoleまたは登録済みのテストトラック編集中に投入してください。")
            require_ready(state, set(item["name"] for item in state["checks"]) - {"artifact", "account", "account_setup"})
            path = Path(release["artifact"])
            expected = ".pkg" if release["platform"] == "macos" else ".ipa"
            if path.suffix != expected:
                raise ValueError("ストア提出用に書き出した成果物を選択してください。")
            remote = adapter.status(release)
            if remote["state"] == "registration_required":
                adapter.create_version(release)
                remote = adapter.status(release)
            returned = remote["state"] in RETURNED
            if remote["state"] not in EDITABLE:
                raise ValueError("App Store Connectで対象版の編集可能な下書きを確認してください。")
            sha = next(item["sha256"] for item in state["checks"] if item["name"] == "artifact")
            known = history(db, release, "upload-build")
            existing = adapter.available_build(release, remote["platform"])
            # Another file may take the number only when the store has no build of it and the last upload surely failed.
            if known and known[0]["digest"] != sha and (existing or known[0]["state"] != "failed"):
                raise ValueError("同じビルド番号で異なる成果物の投入履歴があります。ビルド番号を更新してください。")
            if existing:
                if not known:
                    raise ValueError("同じ版・ビルド番号がストアにあります。公式画面で成果物を照合してください。")
                if existing["attributes"].get("processingState") in ("FAILED", "INVALID"):
                    save_operation(db, release, "upload-build", sha, "rejected", {"processing": existing["attributes"]["processingState"]})
                    raise ValueError("Appleのビルド処理が失敗しました。届いたメールとApp Store Connectの表示で原因を直し、"
                                     "ビルド番号を上げて作り直してください（待っても変わりません）。")
                if existing["attributes"].get("processingState") != "VALID":
                    return {"state": "processing", "build": release["build"]}
                # A version that came back from review still holds the rejected build: the new one takes its place.
                if remote["build"] and remote["build"] != release["build"] and not returned:
                    raise ValueError("対象版に別のビルドが紐づいています。App Store Connectで確認してください。")
                if remote["build"] != release["build"]:
                    adapter.bind_build(remote["version_id"], existing["id"])
                readback = adapter.status(release)
                if readback["build_id"] != existing["id"]:
                    raise ValueError("ストアのビルド紐づけを読み戻せません。")
                save_operation(db, release, "upload-build", sha, "verified", {})
                return {"state": "build_verified", "build": release["build"], "remote": readback}
            # An earlier run is reconciled with the store before the build is sent again.
            if known and earlier_upload(db, release, adapter, remote["platform"], known[0]) == "processing":
                return {"state": "processing", "build": release["build"]}
            argv = adapter.transporter(path)
            if problem := transporter_problem(target):
                raise ValueError(problem)
            if digest(path) != sha:
                raise ValueError("投入前に成果物が変更されました。")
            log = build_log(folder, release, profile.get("repo") or folder, [argv], None)
            save_operation(db, release, "upload-build", sha, "running", {})
            try:
                result = run(argv, timeout=3600, merge=True)
            except subprocess.TimeoutExpired as exc:
                log.add("Transporter", argv, None, exc.output)
                save_operation(db, release, "upload-build", sha, "unknown", {"log": str(log.path)})
                raise ValueError(f"Transporterが時間内に終わりませんでした。App Store Connectのビルド処理を照会してください。ログ: {log.path}") from None
            if result.returncode:
                log.add("Transporter", argv, result.returncode, result.stdout)
                save_operation(db, release, "upload-build", sha, "failed", {"log": str(log.path), "returncode": result.returncode})
                tail = "\n".join(log.excerpt)
                raise ValueError(f"Transporterが終了コード {result.returncode} で止まりました。出力は伏せ字にしてログに残しました: {log.path}\n"
                                 f"{tail}\nApp Store Connectにこのビルドが届いていなければ、原因を直して upload-build をもう一度実行できます。")
            save_operation(db, release, "upload-build", sha, "requested", {})
            return {"state": "processing", "build": release["build"]}
        if command == "draft":
            required = {"screenshots", "metadata", "account", "account_setup"}
            require_ready(state, set(item["name"] for item in state["checks"]) - required)
            if release["platform"] == "android":
                require_ready(state, {"device", "declarations", "checklist", "storefront", "qa", "publication", "conditions", "build_preflight"})
                artifact = next(item["sha256"] for item in state["checks"] if item["name"] == "artifact")
                edit_key = fingerprint([target, keys, artifact])
                mine = next((row for row in history(db, release, "play-edit")
                             if row["digest"] == edit_key and row["state"] in ("open", "validated")), None)
                # An edit built from other inputs, or one whose opening never finished, is thrown away (it was never
                # committed) instead of stopping every later draft.
                discard_play_edits(db, release, adapter, keep=mine["digest"] if mine else None)

                def opened():
                    adapter.status(release)
                    save_operation(db, release, "play-edit", edit_key, "opening", {})
                    created = adapter.new_edit()
                    if not isinstance(created, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", created):
                        raise ValueError("Playが返した編集IDを確認できません。")
                    save_operation(db, release, "play-edit", edit_key, "open", {"edit": created})
                    return created

                edit = json.loads(mine["data"])["edit"] if mine else opened()
                # What a production edit holds is what gets approved and sent. Contact details are never stored, so an
                # approval cannot cover them: on production they are changed on Play Console.
                contact, left = play_contact() if release["track"] != "production" else (None, [])
                try:
                    result = adapter.stage_edit(edit, release, state["images"], target["locales"], artifact, contact)
                except StoreError as error:
                    # An edit Play has dropped (it expires, or another edit replaced it) answers 404 or 400: open a
                    # new one once. A second refusal is reported as it is.
                    if not mine or error.status not in (400, 404):
                        raise
                    discard_play_edits(db, release, adapter)
                    edit = opened()
                    result = adapter.stage_edit(edit, release, state["images"], target["locales"], artifact, contact)
                save_operation(db, release, "play-edit", edit_key, "validated", {"edit": edit})
                if not result.get("release_notes"):
                    left.append(skipped("release_notes", "各言語フォルダに release_notes.txt（500文字以内）がないため、"
                                        "リリースノートは送っていません。"))
                return {**result, **({"skipped": left} if left else {})}
            result = adapter.sync_draft(release, state["images"])
            left = []
            if release["track"] == "production":
                parts = [sync_apple_info(adapter, release, target), sync_apple_terms(adapter, release, target),
                         sync_apple_pack(adapter, release, target), sync_apple_review(adapter, release, target)]
                left = [item for part in parts for item in part.pop("skipped", [])]
                for part in parts:
                    result.update(part)
                if left:
                    result["skipped"] = left
            required_left = [item["item"] for item in left if item["item"] in REQUIRED_DRAFT]
            # Recorded only once every part was saved and read back; what was not sent is kept beside it.
            save_operation(db, release, "listing-draft", listing_draft_digest(target, keys, state["images"]),
                           "partial" if required_left else "verified",
                           {**({"skipped": [item["item"] for item in left]} if left else {}),
                            **({"required": required_left} if required_left else {})})
            return result
        if command == "review-draft":
            if release["platform"] == "android":
                raise ValueError("Play ConsoleのPublishing overviewで変更の範囲を確認してください。")
            require_ready(state, {"intake_production", "publication"})
            remote = adapter.status(release)
            if remote.get("build") != release["build"] or remote["state"] not in EDITABLE | {"READY_FOR_REVIEW"}:
                raise ValueError("App Store Connectで対象版とビルドの下書きを確認してください。")
            if remote["state"] in RETURNED and not rejection_fix(db, target, release):
                raise ValueError("差し戻された版です。指摘に対応し、record-rejection の --fixed で直した内容を記録してから実行してください。")
            result = adapter.review_draft(remote, create=True)
            save_operation(db, release, "review-draft", fingerprint([readback_scope(target), keys["storefront"]]), "verified", {})
            return {"draft": result}
        if command == "submit" and play_production(target, release):
            adapter.plan(release, state["images"], target["locales"],
                         next((item.get("sha256") for item in state["checks"] if item["name"] == "artifact"), None),
                         managed_publishing(db, target, release))
        deferred = getattr(args, "save_approval", None)
        return dispatch_store(db, release, command, adapter, state, keys, deferred or getattr(args, "approve", None), target,
                              save_approval=bool(deferred), use_approval=getattr(args, "use_approval", False))


def run_migration(args):
    try:
        return 0, workspace_migration.run(args)
    except workspace_migration.MigrationStopped as exc:
        return 1, {"error": str(exc)}
    except (sqlite3.Error, OSError) as exc:
        # 旧保存先には書いていない。作りかけの移行先は片付け済みで、新しい保存先は現れていない。
        detail = f" 対象：{exc.filename}" if isinstance(exc, OSError) and exc.filename else ""
        return 1, {"error": "移行を止めました。旧保存先も新しい保存先も変わっていません。権限と空き容量を確認してください。" + detail}


def run_parsed(args):
    try:
        if args.command == "chrome-trial":
            import chrome_trial
            return 0, {"chrome_trial": chrome_trial.inspect(args.repo, args.archive)}
        if args.command == "chrome-go":
            import chrome_rehearsal
            workspace_path = args.workspace.resolve()
            if args.prepare_only:
                return 0, chrome_rehearsal.prepare_run(args.repo, workspace_path, create_new=args.create_new)
            import chrome_driver
            return chrome_driver.execute(args.repo, workspace_path, create_new=args.create_new)
        if args.command == "chrome-draft":
            import chrome_draft
            return 0, {"chrome_draft": chrome_draft.browser_script(
                args.repo, args.archive, args.publisher, args.item, args.resume_revision, args.resume_crx, args.evidence_dir,
                upload_images=args.upload_images, apply_privacy=args.apply_privacy,
                apply_distribution=args.apply_distribution, create_new=args.create_new)}
        with database(args.workspace.resolve()) as db:
            result = execute(args.workspace.resolve(), db, args)
        return 0, result
    except Blocked as exc:
        return 1, {"error": str(exc), "details": exc.result}
    except BuildStopped as exc:
        return 1, {"error": str(exc), "build_stop": exc.info}
    except subprocess.TimeoutExpired:
        return 1, {"error": "登録された処理が時間内に完了しませんでした。実行状況を確認してください。"}
    except sqlite3.Error as exc:
        code = getattr(exc, "sqlite_errorcode", 0)
        if not code:  # Python 3.11未満はコードを持たないので、SQLiteの定型文から読み替える。
            code = next((number for text, number in (("is full", 13), ("is locked", 5), ("malformed", 11),
                                                     ("not a database", 26)) if text in str(exc)), 0)
        # SQLiteの基本コード（拡張コードの下位8ビット）。定数はPython 3.11未満にないので数値で書く。
        message = {
            13: "案件の保存先に空き容量を確保して再実行してください。",
            5: "別の処理が案件を保存中です。終了を待って再実行してください。",
            11: "案件の保存ファイルが壊れています。上書きせずに控えを取り、バックアップから復元してください。",
            26: "案件の保存ファイルが壊れています。上書きせずに控えを取り、バックアップから復元してください。",
        }.get(code & 0xFF, "案件の保存先の権限、空き容量、実行中のLaunch Towerを確認してください。")
        return 1, {"error": message}
    except (ValueError, KeyError, OSError, TypeError, AttributeError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else "設定・ファイル・ツールまたはストア応答を確認してください。"
        if isinstance(exc, OSError) and exc.filename:
            message += f" 対象：{exc.filename}"
        return 1, {"error": message}
    except Exception as exc:
        # 呼び出し元は常にJSONを読む。例外の本文は秘密値を含み得るので、種類と発生位置だけを出す。
        traceback.print_tb(exc.__traceback__, file=sys.stderr)
        return 1, {"error": f"想定外のエラーで中断しました（{type(exc).__name__}）。"
                            "ストアへの操作中だった場合は、再実行の前に状態を再照会してください。"}


def response_line(payload):
    """One result as one line of JSON. A result that cannot be written as JSON is reported as such, never half-written."""
    try:
        return encoded(payload)
    except (TypeError, ValueError):
        return encoded({"error": "処理結果をJSONにできませんでした。再実行の前に状態を再照会してください。"})


# The resident worker that the macOS app keeps open (LaunchTowerBridge.swift reads the same lines).
# 1. Right after it starts it writes WORKER_HELLO as one line, so the caller knows the requests are understood.
# 2. Each request is one line {"args": [...], "workspace": "<optional folder>"}, and each answer is one line of JSON.
# 3. The requests end when its input closes. A line cut off before its newline is never run.
# 4. A request with "progress": true may get lines before its answer that say which part of the command has started:
#    ["progress", {"stage": "<name>", "release": "<ID, when it is about one>"}]. Every answer is a JSON object, so a
#    line that starts as that array is never one. Without the flag nothing but the answer is written.
WORKER_HELLO = {"worker": "launchtower", "protocol": 1}
WORKER_SIGNALS = tuple(getattr(signal, name) for name in ("SIGTERM", "SIGHUP", "SIGINT") if hasattr(signal, name))
WORKER_STOPPED = ("処理が中断されました。保存やストアへの操作の途中だった場合は、再実行の前に状態を再照会してください。")


def isolate_worker_streams():
    """Keep private copies of the request and answer pipes, then point descriptor 0 at /dev/null and descriptor 1 at
    stderr. A command, a child process or a stray print can then neither read the next request nor write into an answer.
    os.dup gives descriptors that child processes do not inherit."""
    requests = os.fdopen(os.dup(0), "rb")
    answers = os.fdopen(os.dup(1), "wb")
    sys.stdout.flush()
    null = os.open(os.devnull, os.O_RDONLY)
    try:
        os.dup2(null, 0)
    finally:
        os.close(null)
    os.dup2(2, 1)
    sys.stdin = open(os.devnull, encoding="utf-8")
    return requests, answers


def process_state():
    """What a command may change in the process and the next request must not inherit."""
    try:
        folder = os.getcwd()
    except OSError:
        folder = None
    return dict(os.environ), folder, {number: signal.getsignal(number) for number in WORKER_SIGNALS}


def restore_process_state(state):
    environment, folder, handlers = state
    if dict(os.environ) != environment:
        os.environ.clear()
        os.environ.update(environment)
    if folder is not None:
        try:
            os.chdir(folder)
        except OSError:
            pass
    for number, handler in handlers.items():
        if handler is not None and signal.getsignal(number) is not handler:
            try:
                signal.signal(number, handler)
            except (ValueError, OSError):  # handlers can only be set from the main thread
                pass


STDIN_COMMANDS = {"tester-check"}


def worker_request(raw, default_workspace, parser=None, listener=None):
    """Run one request line. Returns the answer (None for an empty line) and whether the worker has to stop. `listener`
    hears what the command announces, and only for a request that asked for it (`"progress": true`)."""
    global LISTENER
    import contextlib
    import io
    line = raw.strip()
    if not line:
        return None, False
    try:
        request = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {"error": "配信エンジンへの要求をJSONとして読めません。"}, False
    if not isinstance(request, dict):
        return {"error": "配信エンジンへの要求はJSONオブジェクトで渡してください。"}, False
    args, folder = request.get("args"), request.get("workspace", default_workspace)
    if not isinstance(args, list) or not args or not all(isinstance(item, str) for item in args):
        return {"error": "配信エンジンへの要求には、コマンドと引数を文字列の配列 args で渡してください。"}, False
    if not isinstance(folder, (str, Path)) or not str(folder).strip():
        return {"error": "保存先 workspace は空でない文字列で渡してください。"}, False
    usage, shown = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(shown), contextlib.redirect_stderr(usage):
            parsed = parse(["--workspace", str(folder), *args], parser)
    except SystemExit as exc:
        if exc.code in (0, None):
            return {"error": "ヘルプは単発の実行（launchtower.py <コマンド> --help）で表示してください。"}, False
        lines = usage.getvalue().strip().splitlines()
        return {"error": lines[-1] if lines else "コマンドの引数を確認してください。"}, False
    if parsed.command == "worker":
        return {"error": "worker の中で worker は起動できません。"}, False
    if parsed.command in STDIN_COMMANDS:
        # The worker's standard input carries the requests: a command that reads its own input there would count nothing.
        return {"error": f"{parsed.command} は標準入力を読むため、単発の実行（launchtower.py {parsed.command}）で使ってください。"}, False
    # The parser is reused, so a list default (action="append") must not be shared with the next request.
    for name, value in vars(parsed).items():
        if isinstance(value, list):
            setattr(parsed, name, list(value))
    state = process_state()
    LISTENER = listener if request.get("progress") is True else None
    try:
        return run_parsed(parsed)[1], False
    except (SystemExit, KeyboardInterrupt):
        # A terminate or hang-up signal unwinds the command (android_capture). Answer, then stop as asked.
        return {"error": WORKER_STOPPED}, True
    finally:
        LISTENER = None
        restore_process_state(state)


def serve_worker(default_workspace, requests, answers):
    """Answer each request line with one line of JSON until the requests end. Returns the exit code."""
    def answer(payload):
        answers.write(response_line(payload).encode("utf-8") + b"\n")
        answers.flush()

    def progress(stage, release):
        answers.write(encoded(["progress", {"stage": stage, **({"release": release} if release else {})}]).encode("utf-8") + b"\n")
        answers.flush()

    parser = build_parser()
    try:
        answer(WORKER_HELLO)
        for raw in requests:
            if not raw.endswith(b"\n"):
                break  # cut off: whoever sent it is gone, and part of a command is never run
            payload, stop = worker_request(raw, default_workspace, parser, progress)
            if stop:
                # Close the requests before answering: once the answer arrives, any later request fails to be written
                # instead of being taken in and never answered, so the caller knows it was not run.
                requests.close()
            if payload is not None:
                answer(payload)
            if stop:
                break
    except BrokenPipeError:
        pass  # whoever asked is gone; nothing is left to answer
    except KeyboardInterrupt:
        return 130
    return 0


def main():
    args = parse()
    if args.command == "worker":
        requests, answers = isolate_worker_streams()
        return serve_worker(args.workspace.resolve(), requests, answers)
    if args.command == "migrate-workspace":
        # 新しい保存先を台帳ごと作ってしまわないよう、run_parsed（台帳を開く）を通さない。
        code, payload = run_migration(args)
    else:
        code, payload = run_parsed(args)
    print(response_line(payload))
    return code


if __name__ == "__main__":
    sys.exit(main())
