#!/usr/bin/env python3
"""Shared local StoreGate workflow for the CLI and the macOS app."""
import argparse
import hashlib
import glob
import importlib.util
import json
import os
import plistlib
import re
import sqlite3
import subprocess
import sys
import traceback
import zipfile
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path

from assets import PLAY_COUNTS, SLOTS, inspect_images
from approval import changes_since, comparable_sections, packet_sections, section
from builds import (build_commands, build_host, digest, file_identity, git_source, lock,
                    manifest_digest, run, tree_digest)
from intake import (BASE, DECLARATIONS, REUSABLE, WORLDWIDE, checklist, identity as intake_identity,
                    open_questions, registration_matches, save_answers, unresolved as unanswered)
import fixplan
from idrules import bundle_problem
from jdk import resolve_jdk
from leadtimes import lead_times
from preflight import (auth_checks, build_inputs, build_outputs, capacity_checks, device_choices, device_inventory,
                       local_checks, probe_store, signing_inputs, tool_checks)
import start as guide
from readback import device_readback, store_readback
from requirements import CONDITIONS as STORE_CONDITIONS, APP_CONDITIONS, console_source, production_access_blocked
from requirements import validate as validate_requirements
from testing import TEST_STAGES, latest_qa_issues, save_observation, test_progress, validate_invite
from workflow import (NON_GATING, PUBLISHED, REVIEW_APPROVED, REVIEW_REJECTED, REVIEW_WAIT, SUBMISSION_READY,
                      decorate_steps, environment_steps, test_steps, workflows)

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
IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}\Z")
REGISTRATION_CHANGED = "ストア登録先が変わりました。対象版の配信設定を再登録してください。"


def now():
    return datetime.now(timezone.utc).isoformat()


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def fingerprint(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


def workspace():
    return Path(os.environ.get("STOREGATE_WORKSPACE_DIR") or Path.home() / "Library/Application Support/StoreGate")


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
        fields_only(target, "bundle store_id provider auth_env team_id signer_sha256 build_method build_command preflight qa_command capture_command project scheme archive export_options export_path gradle_task bundletool java_home required_entries slots locales placement_groups play_staging issuer_id transporter_key_id privacy_manifest_sources qa_required play_console_developer_id play_console_app_id")
        problem = bundle_problem(target["bundle"], [platform])
        if problem:
            raise ValueError(problem)
        if target["build_method"] not in {"flutter", "xcode", "gradle", "ci"}:
            raise ValueError("ビルド方式を確認してください。")
        for name in ("store_id", "provider", "auth_env", "team_id", "issuer_id", "transporter_key_id"):
            if target.get(name):
                token(target[name])
        console_ids = ("play_console_developer_id", "play_console_app_id")
        if any(key in target for key in console_ids) and (platform != "android" or any(
                not isinstance(target.get(key), str) or not re.fullmatch(r"[0-9]{1,24}", target[key]) for key in console_ids)):
            raise ValueError("Play Consoleの開発者IDとアプリIDを数字の文字列で両方登録してください。")
        for name in ("build_command", "preflight", "qa_command", "capture_command"):
            if name in target:
                argv = target[name]
                if not isinstance(argv, list) or not argv or any(not isinstance(arg, str) or not arg for arg in argv):
                    raise ValueError("実行するコマンドを引数の配列で指定してください。")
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
        for name in ("project", "archive", "export_options", "export_path", "bundletool", "java_home"):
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
    fields_only(value, "app platform version build track pack artifact artifact_pattern metadata regions region_scope price purchases publication first test_plan")
    if value["app"] != profile["id"]:
        raise ValueError("配信設定のアプリが一致しません。")
    target = profile["targets"][value["platform"]]
    version, build = token(value["version"]), token(value["build"])
    track = token(value.get("track", "production"))
    if target["platform"] != "android" and track != "production":
        raise ValueError("Appleのストア配信案件はproductionを指定してください。")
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
    regions = value.get("regions", [])
    if not isinstance(regions, list) or any(not isinstance(region, str) or not re.fullmatch(r"[A-Z]{2}", region)
                                            for region in regions):
        raise ValueError("配信地域には二文字の地域コードを指定してください。")
    region_scope = value.pop("region_scope", None)
    if region_scope is not None:
        if region_scope != WORLDWIDE or track != "production":
            raise ValueError("全世界配信は本番案件の region_scope に worldwide を指定してください。")
        value["region_scope"] = region_scope
    value["regions"] = sorted(set(regions))
    for name in ("pack", "artifact", "artifact_pattern", "metadata"):
        value[name] = absolute(source.parent, value.get(name))
    value.update(version=version, build=build, track=track,
                 id="/".join((value["app"], value["platform"], version, build, track)))
    return value


@contextmanager
def database(folder):
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    path = folder / "delivery.sqlite3"
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            PRAGMA foreign_keys = ON;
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
            CREATE INDEX IF NOT EXISTS readbacks_release_scope
                ON readbacks(release, scope, kind, subject, id);
        """)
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


def profile_repo(db, release_id):
    return fetch(db, "profiles", fetch(db, "releases", release_id)["app"])["repo"]


def release_defaults(db):
    row = db.execute("SELECT data FROM settings WHERE id = 'release_defaults'").fetchone()
    return json.loads(row["data"])["regions"] if row else None


def record(db, release, name, digest, state, data):
    with db:
        db.execute("INSERT OR REPLACE INTO evidence VALUES (?, ?, ?, ?, ?, ?)",
                   (release["id"], name, digest, state, encoded(data), now()))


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


def contexts(profile, target, release, source, images, artifact):
    identity = [target["platform"], target["bundle"], release["version"], release["build"], release["track"]]
    store = [identity, target.get("store_id"), target.get("provider"), target.get("auth_env")]
    if "play_console_app_id" in target:
        store.extend([target["play_console_developer_id"], target["play_console_app_id"]])
    local_metadata = release.get("metadata")
    listing = tree_digest(Path(local_metadata)) if local_metadata and Path(local_metadata).is_dir() else None
    assets = [{key: value for key, value in image.items() if key != "path"} for image in images]
    terms = [release.get(key) for key in ("regions", "price", "purchases", "publication", "first")]
    if release.get("region_scope") == WORLDWIDE:
        terms.append(WORLDWIDE)
    artifact_digest = artifact.get("sha256")
    guard_rules = [digest(ROOT / name) for name in (
        "agent-os/hooks/storegate-guard.sh", "scripts/fleet-sweep.py", "scripts/macos-source-audit.py",
        "scripts/android-target-sdk.py", "scripts/validate-privacy-manifest.py",
        "scripts/deadline-checker.py", "data/regulatory-deadlines.json"
    )]
    listing_rules = digest(ROOT / "scripts/metadata-audit.py")
    source_rules = [identity, profile["repo"], source, guard_rules]
    if target["platform"] == "android":
        source_rules.extend([artifact_digest, artifact.get("sdk")])
    if target.get("privacy_manifest_sources"):
        source_rules.extend([target["privacy_manifest_sources"], artifact_digest])
    inputs = {
        "source": source_rules,
        "build_preflight": [identity, source, target.get("preflight")] +
                           ([target["java_home"]] if target.get("java_home") else []),
        "metadata": [identity, listing, target["locales"], listing_rules],
        "account": store,
        "declaration_plan": [store, source, terms],
        "device": [identity, artifact_digest],
        "declarations": [store, source, artifact_digest, terms],
        "checklist": [store, source, artifact_digest, assets, listing, terms, guard_rules, listing_rules],
        "storefront": [store, artifact_digest, assets, listing, terms],
        "qa": [identity, artifact_digest, target.get("qa_command")],
        "publication": [store, terms],
    }
    answers = {item["key"]: item["value"] for item in checklist(release, target)["fields"]
               if item["state"] == "saved" and item["key"] not in (*BASE, "test_plan")} if release.get("intake") else {}
    declarations = {key: answers[key] for key in DECLARATIONS if key in answers}
    if declarations:
        for name in ("declaration_plan", "declarations", "checklist"):
            inputs[name].append(declarations)
    if answers.get("supported_devices"):
        inputs["storefront"].append(answers["supported_devices"])
        inputs["checklist"].append(answers["supported_devices"])
    return {name: fingerprint(value) for name, value in inputs.items()}


def artifact_status(target, release):
    if not release.get("artifact"):
        return finding("artifact", "pending", "署名済み成果物を登録するかビルドしてください。")
    try:
        path = Path(release["artifact"])
        artifact = file_identity(path, target)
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
        return fingerprint(list(intake_identity(target).values()))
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
    return fingerprint([intake_identity(target), release["id"], artifact.get("sha256"), release.get("test_plan"),
                        {key: release.get(key) for key in (*BASE, "region_scope")}])


def record_qa_gap(db, target, release, args):
    scope = testing_scope(target, release)
    if scope is None or args.operation not in release.get("test_plan", {}).get(args.device, ()):
        raise ValueError("対象版のQA計画に登録された端末と操作を指定してください。")
    artifact = artifact_status(target, release)
    if artifact["state"] != "pass" or not args.note.strip():
        raise ValueError("署名済み成果物を照合し、本人判断と残るリスクを記録してください。")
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


def readback_scope(target):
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
    if not target.get("store_id") or not target.get("provider"):
        raise ValueError("管理画面で照合したストアIDとアカウントをアプリ設定に登録してください。")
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
        version, build = token(args.version), token(args.build)
        matches = (version, build) == (release["version"], release["build"])
        result = {"source": "app_settings" if args.surface == "running_app" else "device_manual",
                  "outcome": "matches" if matches else "mismatch", "version": version, "build": build,
                  "message": args.note.strip()}
        save_readback(db, target, release, args.surface, args.device.strip(), result)
    return saved_readbacks(db, target, release)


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


def attach_workflow(db, target, release, state, keys=None):
    readbacks = saved_readbacks(db, target, release)
    edit = history(db, release, "play-edit") if release["platform"] == "android" else []
    artifact = next((item for item in state["checks"] if item["name"] == "artifact"), {})
    edit_current = bool(keys and edit and edit[0]["digest"] == fingerprint([target, keys, artifact.get("sha256")]))
    conditions = saved_conditions(db, target, release)
    account_condition = conditions.get("account", {}).get("value")
    agreement_condition = conditions.get("agreements", {}).get("value")
    account_check = next((item for item in state["checks"] if item["name"] == "account"), None)
    if account_check and account_check["state"] in {"pending", "stale"} and account_condition == "ready" and agreement_condition == "active":
        account_check.update(state="pass", message="対象アプリに紐づくアカウントと契約を管理画面で確認済みです。")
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
    if release["track"] == "production" and release.get("regions") and isinstance(store_regions.get("value"), list):
        planned, saved = set(release["regions"]), set(store_regions["value"])
        if planned != saved:
            missing, unexpected = sorted(planned - saved), sorted(saved - planned)
            state["checks"].append(finding("store_regions", "blocked",
                f"予定とストアの配信地域が異なります。未設定: {', '.join(missing) or 'なし'}／予定外: {', '.join(unexpected) or 'なし'}。",
                missing=missing, unexpected=unexpected, **store_regions))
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
                 intake=observed_intake(release, target, conditions), draft_settings={
        "play_staging": bool(target.get("play_staging")), "play_edit_state": (
            edit[0]["state"] if edit_current else "changed" if edit else None),
        "api_ready": auth_checks(target, release)[0]["outcome"] == "credential_present",
        "upload_ready": (target.get("issuer_id") and target.get("transporter_key_id") and
                         (artifact.get("format") in {".ipa", ".pkg"})),
        "listing_verified": bool(keys and any(row["digest"] == fingerprint([readback_scope(target), keys["metadata"], state.get("images", [])])
                                                for row in history(db, release, "listing-draft"))),
        "review_verified": bool(keys and any(row["digest"] == fingerprint([readback_scope(target), keys["storefront"]])
                                               for row in history(db, release, "review-draft"))),
        "local_draft_prepared": bool(keys and any(row["digest"] == fingerprint([keys, "test" if release["track"] != "production" else "production"])
                                                   and row["state"] == "console_required" for row in history(db, release, "resume-local_draft"))),
    })
    state["checks"] = list({item["name"]: item for item in state["checks"]}.values())
    state["workflow"] = workflows(release, state, readbacks)
    return state


def incomplete_snapshot(db, target, release, message):
    state = {"checks": [finding("source", "not_checked", message)], "regions": release.get("regions", []),
             "can_run_qa": False, **testing_section(db, target, release)}
    return attach_workflow(db, target, release, state)


def snapshot(db, profile, release):
    target = profile["targets"][release["platform"]]
    images, problems = inspect_images(release.get("pack"), target["platform"], target["locales"],
                                      target["locales"][0], target.get("slots", {}))
    artifact = artifact_status(target, release)
    source = git_source(Path(profile["repo"]))
    keys = contexts(profile, target, release, source, images, artifact)
    keys["finding_review"] = fingerprint([keys["source"], keys["checklist"], artifact.get("sha256")])
    # 素材パックが未登録なのは未着手。登録した内容の不備だけを要対応にする。
    stages = [finding("screenshots", "pending" if not release.get("pack") else "blocked" if problems else "pass",
                      "\n".join(problems) if problems else f"{len(images)} 枚の掲載画像を照合しました。"), artifact]
    if target.get("preflight"):
        stages.append(observe(db, release, "build_preflight", keys["build_preflight"],
                              "アプリの配布設定を検査してください。"))
    terms_set = (registration_matches(release, target)
                 and release.get("regions") and isinstance(release.get("price"), str)
                 and release["price"].strip() and release.get("publication")
                 and type(release.get("purchases")) is bool and type(release.get("first")) is bool)
    if terms_set:
        conditions = "配信条件を登録しました。"
    elif release.get("region_scope") == WORLDWIDE and not release.get("regions"):
        conditions = "全世界配信を予定しています。公式ストアの配信対象地域を照合し、地域コードの一覧を登録してください。"
    else:
        conditions = "価格・地域・支援購入・公開方式・初回扱いを確定してください。"
    stages.append(finding("conditions", "pass" if terms_set else "pending", conditions))
    report = checklist(release, target)
    if report["saved_at"] and release["track"] == "production":
        pending = unanswered(report, (*BASE, *DECLARATIONS, "supported_devices"))
        if pending:
            stages.append(finding("intake_production", "pending", "開始時の確認リストで確認する項目\n" + "、".join(pending),
                                  category="decision"))
    source_check = observe(db, release, "source", keys["source"], "ソース監査を実行してください。")
    if source_check["state"] in {"pass", "blocked"} and "findings" in source_check:
        for item in source_check["findings"]:
            if not {"id", "severity", "title", "file", "fix"} <= item.keys():
                continue
            item["finding_key"] = fingerprint({name: item[name] for name in ("id", "severity", "title", "file", "fix")})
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
        stages.append(observe(db, release, name, keys[name], prompt))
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
    store, console = STORES[target["platform"]]

    publication = next((item for item in stages if item["name"] == "publication"), None)
    blocked = next((item["message"] for item in stages if item["state"] != "pass"), None)
    if publication and publication["state"] == "pass":
        blocked = "予定地域で対象版の公開を確認しました。"
    state = {"id": release["id"], "app": profile["name"], "platform": target["platform"], "store": store,
            "console": console, "bundle": target["bundle"], "store_id": target.get("store_id"),
            "version": release["version"], "build": release["build"], "track": release["track"],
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
    record(db, release, "finding-" + args.finding, keys["finding_review"], "reviewed", {"message": note, "decision": {
        "outcome": args.outcome, "note": note, "evidence": evidence, "artifact_sha256": checks["artifact"]["sha256"],
    }})
    return snapshot(db, profile, release)[0]


def audit(db, profile, release):
    target = profile["targets"][release["platform"]]
    state, keys = snapshot(db, profile, release)
    artifact = next(item for item in state["checks"] if item["name"] == "artifact")
    if target.get("preflight"):
        audit_build_preflight(db, profile, release, target, keys["build_preflight"])
    audit_source(db, profile, release, target, artifact, keys["source"])
    if release.get("metadata"):
        audit_metadata(db, release, target, keys["metadata"])


def audit_build_preflight(db, profile, release, target, key):
    try:
        environment = resolve_jdk(target).environment() if target["platform"] == "android" else None
        result = run(expand(target["preflight"], release), profile["repo"], env=environment)
        message = ("アプリの配布設定を検査しました。" if not result.returncode else
                   "アプリの配布設定を確認してください。登録された事前検査が通っていません。")
        outcome = "blocked" if result.returncode else "pass"
    except ValueError as exc:
        outcome, message = "blocked", str(exc)
    record(db, release, "build_preflight", key, outcome, {"message": message})

def audit_source(db, profile, release, target, artifact, key):
    command = ["bash", str(ROOT / "agent-os/hooks/storegate-guard.sh"), profile["repo"], "--platform", release["platform"]]
    sdk_evidence = {}
    if target["platform"] == "android" and artifact["state"] == "pass" and artifact.get("format") == ".aab":
        command.extend(["--android-artifact-sdk", str(int(artifact["sdk"]))])
        sdk_evidence["android_target"] = {"sdk": artifact["sdk"], "artifact_sha256": artifact["sha256"]}
    env = dict(os.environ)
    env.pop("APP_STORE_GUARD_OK", None)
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


def audit_metadata(db, release, target, key):
    cmd = [sys.executable, str(ROOT / "scripts/metadata-audit.py"), release["metadata"],
           "--platform", "google" if target["platform"] == "android" else "apple", "--check-urls", "--release-check"]
    if target["platform"] != "android" and release["track"] == "production" and release.get("first") is True:
        cmd.append("--require-review-notes")
    meta = run(cmd, timeout=240)
    state = {0: "pass", 2: "blocked"}.get(meta.returncode, "not_checked")
    record(db, release, "metadata", key, state,
           {"message": meta.stdout.decode(errors="replace").strip() or "掲載原稿の監査結果を確認してください。"})


def build(db, profile, release):
    target = profile["targets"][release["platform"]]
    repo = Path(profile["repo"])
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
        if target.get("preflight"):
            result = run(expand(target["preflight"], release), repo, env=environment)
            if result.returncode:
                raise ValueError("アプリの配布設定が未完了です。登録されたビルド前検査を確認してください。")
        previous = candidates()
        for argv in commands:
            result = run(expand(argv, release), repo, timeout=7200, env=environment)
            if result.returncode:
                raise ValueError(f"ビルドが終了コード {result.returncode} を返しました。アプリのビルド手順と署名を確認してください。")
        changed = [path for path, modified in candidates().items() if previous.get(path) != modified]
        if len(changed) != 1:
            raise ValueError("今回生成した成果物を一意に特定できません。出力パスを確認してください。")
        release["artifact"] = changed[0]
        result = artifact_status(target, release)
        if result["state"] != "pass":
            raise ValueError(result["message"])
        save_config(db, "releases", release)
    state, _ = snapshot(db, profile, release)
    return state


def list_releases(db, folder=None):
    registered = []
    for row in db.execute("SELECT data FROM releases ORDER BY id"):
        release = json.loads(row["data"])
        profile = None
        try:
            profile = fetch(db, "profiles", release["app"])
            state, _ = snapshot(db, profile, release)
            target = profile["targets"][release["platform"]]
            state["start_checks"] = auth_checks(target, release) + capacity_checks(folder or workspace(), profile["repo"], target, release)
        except (ValueError, KeyError, OSError, subprocess.TimeoutExpired) as exc:
            state = {**release, "app": (profile or {}).get("name", release["app"]),
                     "next": str(exc), "checks": [], "images": []}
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
    return packet_sections(release, target, state, state["readbacks"], action, metadata_digest,
                           linked_test_statuses(db, target, release))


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


def sync_apple_pack(adapter, release):
    """Save the review notes and declarations that the owner wrote into the listing folder, if any."""
    from stores import apple_declarations_from_pack, review_notes_from_pack
    if not release.get("metadata"):
        return {}
    folder, done = Path(release["metadata"]), {}
    if (folder / PACK_FILES[0]).is_file():
        done["review_notes"] = adapter.sync_review_notes(release, review_notes_from_pack(release))["state"]
    if (folder / PACK_FILES[1]).is_file():
        answers = apple_declarations_from_pack(release)
        done["age_rating"] = adapter.sync_age_rating(release, answers["ageRating"])["state"]
        done["export_compliance"] = adapter.sync_build_encryption(release, answers["usesNonExemptEncryption"])["state"]
    return done


def sync_apple_terms(adapter, release):
    """Set the release method, copyright and a free price on the store draft. Priced apps are never touched."""
    from stores import RELEASE_TYPES, apple_declarations_from_pack
    if not release.get("metadata"):
        return {}
    answers = apple_declarations_from_pack(release) if (Path(release["metadata"]) / PACK_FILES[1]).is_file() else {}
    done = {}
    if release.get("publication") in RELEASE_TYPES:
        done["version_terms"] = adapter.sync_version_terms(release, answers.get("copyright"))["state"]
    if str(release.get("price") or "").strip().lower() == "free":
        done["price"] = adapter.sync_free_price(release, answers.get("baseTerritory"))["state"]
    return done


REVIEW_STAGES = (("rejected", REVIEW_REJECTED), ("in_review", {"IN_REVIEW"}), ("waiting", REVIEW_WAIT),
                 ("approved", REVIEW_APPROVED), ("published", PUBLISHED), ("draft", SUBMISSION_READY))
REVIEW_NEXT = {
    "draft": "審査にはまだ送信されていません。",
    "waiting": "Appleの審査待ちです。対応は不要です。時間をおいて再確認してください。",
    "in_review": "審査中です。対応は不要です。",
    "approved": "承認されました。公開方法が手動なら、公開の承認(publish)が必要です。",
    "published": "公開されています。ストアページで版と配信地域を確認してください。",
    "rejected": "差し戻されました。理由はApp Store ConnectのResolution Centerとメールで確認し、"
                "record-rejection で指摘番号を記録すると、該当する修正案を表示します。",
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
    patterns = json.loads((ROOT / "data/rejection-patterns.json").read_text())["patterns"]
    found = [{"id": item["id"], "title": item["title"], "severity": item["severity"], "fix": item["fix"]}
             for item in patterns if item.get("platform") in ("apple", "both") and (
                 item.get("guideline") == guideline or str(item.get("guideline", "")).startswith((guideline + ".", guideline + "(")))]
    save_operation(db, release, "rejection-note", fingerprint([guideline, note]), "recorded",
                   {"guideline": guideline, "note": note, "patterns": [item["id"] for item in found], "recorded_at": now()})
    return {"state": "recorded", "guideline": guideline, "patterns": found,
            "message": "" if found else "このリポジトリに該当するパターンはありません。Resolution Centerの文面に沿って対応してください。"}


def submit_with_saved_approval(folder, db, release):
    """Submit for review only when an approval saved earlier matches the current summary exactly.
    It never saves an approval itself and never publishes."""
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
    return row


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
        if previous["state"] in {"running", "unknown", "requested"}:
            if adapter.reconciled(action, details["before"], remote, release, details):
                save_operation(db, release, action, previous["digest"], "received", details)
                return {"state": "received", "remote": remote}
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
    confirmation = fingerprint(summary)
    if use_approval:
        approvals = history(db, release, "authorization-" + action)
        if not approvals or approvals[0]["digest"] != confirmation:
            previous = json.loads(approvals[0]["data"]) if approvals else {}
            return {"state": "approval_changed" if approvals else "confirmation_required",
                    "confirmation": confirmation, "summary": summary,
                    "changes": changes_since(previous.get("sections"), sections),
                    "changed_inputs": [key for key, value in summary.items() if value != previous.get("summary", {}).get(key)]}
        approval = approvals[0]["digest"]
    if approval is None:
        return {"state": "confirmation_required", "confirmation": confirmation, "summary": summary}
    if approval != confirmation:
        raise StoreError("確認後に内容が変わりました。対象版と差分を確認し直してください。")
    if save_approval:
        save_operation(db, release, "authorization-" + action, confirmation, "approved", {"summary": summary, "sections": sections})
        return {"state": "approval_saved", "confirmation": confirmation, "summary": summary}
    save_operation(db, release, action, confirmation, "running", summary)
    try:
        adapter.apply(action, remote, operation)
    except StoreError as exc:
        save_operation(db, release, action, confirmation, "unknown" if exc.uncertain else "rejected", summary)
        raise
    save_operation(db, release, action, confirmation, "requested", summary)
    observed = adapter.status(release)
    if adapter.reconciled(action, remote, observed, release, summary):
        save_operation(db, release, action, confirmation, "received", summary)
        return {"state": "received", "remote": observed}
    return {"state": "requested", "remote": observed}


def attest(db, profile, release, args):
    state, keys = snapshot(db, profile, release)
    if not args.note.strip():
        raise ValueError("確認結果・根拠を記録してください。")
    if args.check in {"device", "declarations", "storefront"} and any(
        item["name"] == "artifact" and item["state"] != "pass" for item in state["checks"]
    ):
        raise ValueError("対象成果物の署名と版を照合してから記録してください。")
    evidence = {"message": args.note.strip()}
    if args.check == "publication":
        if not release["regions"] or sorted(args.region or []) != release["regions"]:
            raise ValueError("予定地域すべてで対象版の入手を確認してください。")
        from stores import Apple, Google
        target = profile["targets"][release["platform"]]
        adapter = Google(target) if release["platform"] == "android" else Apple(target)
        remote = adapter.status(release)
        if not adapter.is_published(release, remote):
            raise ValueError("対象版が配信中であることをストアAPIから確認できません。")
        evidence.update(source="manual", regions=release["regions"], remote=remote)
    record(db, release, args.check, keys[args.check], args.outcome, evidence)
    return snapshot(db, profile, release)[0]


def environment_checks(folder, profile, target, release):
    checks = auth_checks(target, release) + capacity_checks(folder, profile["repo"], target, release)
    checks.extend(device_choices(checklist(release, target)))
    if (inventory := device_inventory(target)) is not None:
        checks.append(inventory)
    return checks


def preflight(db, profile, release, with_store, folder=None):
    target = profile["targets"][release["platform"]]
    _, console = STORES[release["platform"]]
    try:
        source = git_source(Path(profile["repo"]))
        keys = contexts(profile, target, release, source, [], {})
        plan_scope = keys["declaration_plan"]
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
    evidence = {"message": message, "source": "apple_public_storefront", "storefronts": rows, "remote": remote}
    record(db, release, "publication", keys["publication"], outcome, evidence)
    return {"state": "verified" if outcome == "pass" else "unconfirmed", **evidence}


def approval_packet(db, profile, release, action, save_baseline):
    if release["track"] != "production":
        raise ValueError("本番トラックの対象版で確認票を開いてください。")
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
    return {"approval_packet": {"action": action, "sections": sections,
                                "baseline_at": previous.get("recorded_at"),
                                "changes": changes_since(previous.get("sections"), sections)}}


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
    if args.store:
        result = store_readback(target, release, phase)
        save_readback(db, target, release, phase + "_store", "", result)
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
    if args.device:
        alias = args.device.strip()
        result = device_readback(target, release, args.device_id)
        save_readback(db, target, release, "device", alias, result)
        progress.append({"check": "device", "outcome": result["outcome"], "device": alias})
    if (getattr(args, "build_missing", False) and local_issue is None and target["build_method"] != "ci"
            and not (release.get("artifact") and Path(release["artifact"]).exists())):
        try:
            build(db, profile, release)
            state, keys = snapshot(db, profile, release)
            progress.append({"check": "build", "outcome": "verified"})
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            issue = str(exc) if isinstance(exc, ValueError) else "ビルドを完了できません。登録した出力を確認してください。"
            progress.append({"check": "build", "outcome": "unconfirmed", "message": issue})
        save_operation(db, release, "resume-build", fingerprint([keys, phase]), progress[-1]["outcome"],
                       {"message": progress[-1].get("message")})
    selected = []
    if (args.prepare or advance) and local_issue is None:
        selected = state["workflow"]["pending_audits" if args.prepare else "automatic_audits"]
        for name in selected:
            try:
                if name == "source":
                    artifact = next(item for item in state["checks"] if item["name"] == "artifact")
                    audit_source(db, profile, release, target, artifact, keys[name])
                elif name == "metadata":
                    audit_metadata(db, release, target, keys[name])
                else:
                    audit_build_preflight(db, profile, release, target, keys[name])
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
            and platform in ("ios", "macos")):
        progress.append(submit_with_saved_approval(folder, db, release))
        try:
            state, keys = snapshot(db, profile, release)
        except (ValueError, OSError, subprocess.TimeoutExpired):
            local_issue = "送信後の状態を読み戻せません。対象版のストア状態を公式画面で確認してください。"
            attach_workflow(db, target, release, state)
    workflow = state["workflow"]
    steps = workflow["phases"][phase]
    if steps[0]["state"] != "complete":
        steps.extend(decorate_steps(release, state, phase, environment_steps(environment)))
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
    return {"resume": {"id": release["id"], "phase": phase, "state": steps[0]["state"], "steps": steps,
                       "progress": progress, "workflow": workflow, "readbacks": state["readbacks"],
                       "checks": state["checks"], "runnable": runnable, "local_issue": local_issue,
                       "intake": state["intake"], "environment": environment, "store_conditions": state["store_conditions"],
                       "operations": operation_statuses(db, release), **({"testing": state["testing"]} if "testing" in state else {})}}


def parse():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=workspace())
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    commands.add_parser("migrate")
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
    first.add_argument("--finish", action="store_true", help="回答から登録用の設定ファイルを作る（登録はしない）")
    first.add_argument("--register", action="store_true", help="確認した設定ファイルをこの端末の案件として登録する（ストアには何も送らない）")
    plan = commands.add_parser("fix-plan", help="ガード指摘の修正案を読み取りだけで表示する（ファイルは変更しない）")
    plan.add_argument("id", nargs="?", help="登録済みの対象版")
    plan.add_argument("--repo", type=Path, help="登録前に確認するアプリのフォルダ")
    ids = commands.add_parser("store-ids", help="ストアにアプリを作った後に分かるIDを、登録済みのプロファイルへ足す（秘密情報は扱わない）")
    ids.add_argument("app", help="アプリID（プロファイルのid）")
    ids.add_argument("--values-json", help="対象ストアごとのIDをJSONで指定。省略すると不足項目と確認場所を表示")
    kickoff = commands.add_parser("kickoff", help="確認した対象版の開始時質問をまとめて表示する")
    kickoff.add_argument("ids", nargs="+", metavar="ID")
    kickoff.add_argument("--store", action="store_true", help="確認済みの対象だけストアAPIで読み取り照会する")
    receipt = commands.add_parser("import-qa")
    receipt.add_argument("id")
    receipt.add_argument("file", type=Path)
    precheck = commands.add_parser("preflight", help="配布設定を診断し、初回に必要な確認を表示する")
    precheck.add_argument("id")
    precheck.add_argument("--store", action="store_true", help="対象ストアを読み取り照会する")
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
    packet = commands.add_parser("approval-packet", help="対象版の承認用確認票を作る")
    packet.add_argument("id")
    packet.add_argument("--action", choices=("submit", "publish"), default="submit")
    packet.add_argument("--baseline", action="store_true", help="現在の確認票を差分比較用に保存する")
    commands.add_parser("test-status", help="対象版のテストの記録を表示する").add_argument("id")
    commands.add_parser("review-contact", help="審査連絡先を環境変数からAppleの下書きへ保存する").add_argument("id")
    commands.add_parser("review-notes", help="掲載原稿フォルダの審査メモをAppleの下書きへ保存する").add_argument("id")
    commands.add_parser("apple-declarations", help="年齢制限と輸出コンプライアンスの回答をAppleへ保存する").add_argument("id")
    commands.add_parser("review-watch", help="Appleの審査状態を読み取り、前回からの変化を表示する（定期実行できる）").add_argument("id")
    rejection = commands.add_parser("record-rejection", help="差し戻しで指摘された番号を記録し、該当する修正案を表示する")
    rejection.add_argument("id")
    rejection.add_argument("--guideline", required=True, help="例　2.1 や 5.1.1")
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
    for name in ("check", "build", "prepare", "status", "store-status", "submit", "publish", "verify-publication",
                 "attest", "qa", "capture", "review-draft", "draft", "upload-build"):
        command = commands.add_parser(name)
        command.add_argument("id", nargs="?" if name == "prepare" else None)
        if name in ("submit", "publish"):
            permission = command.add_mutually_exclusive_group()
            permission.add_argument("--approve")
            permission.add_argument("--save-approval", help="確認済みの操作を保存する。ストアには送信しない")
            permission.add_argument("--use-approval", action="store_true", help="同じ影響範囲の保存済み承認で実行する")
        if name == "attest":
            command.add_argument("check", choices=[*MANUAL, "publication", "declaration_plan"])
            command.add_argument("--outcome", default="pass", choices=("pass", "blocked"))
            command.add_argument("--note", required=True)
            command.add_argument("--region", action="append")
    return parser.parse_args()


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
    if command == "start":
        row = db.execute("SELECT data FROM settings WHERE id = ?", (guide.DRAFT_ID,)).fetchone()
        draft = json.loads(row["data"]) if row else {"id": guide.DRAFT_ID, "answers": {}}
        if draft.get("registered") and not (args.finish or args.register):
            # A registered draft is used up: the next call starts the questions for another app.
            draft = {"id": guide.DRAFT_ID, "answers": {}}
        if args.answers_json is not None:
            try:
                answers = json.loads(args.answers_json)
            except ValueError:
                raise ValueError("回答をJSONオブジェクトで指定してください。") from None
            draft = guide.update(draft, answers)
            save_config(db, "settings", draft)
        if args.finish or args.register:
            app, profile, releases = guide.files(draft["answers"])
            if args.register and not draft.get("written"):
                raise ValueError("先に --finish で登録用ファイルを作り、内容を確認してください。")
            target_folder = folder / "starts" / app
            if args.finish:
                target_folder.mkdir(parents=True, exist_ok=True)
                (target_folder / "profile.json").write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n")
                for name, release in releases.items():
                    (target_folder / name).write_text(json.dumps(release, ensure_ascii=False, indent=2) + "\n")
                draft = {**draft, "written": app}
                save_config(db, "settings", draft)
                return {"start": {**guide.report(draft), "state": "files_ready", "folder": str(target_folder),
                                  "files": ["profile.json", *releases],
                                  "next": "内容を確認し、問題なければ `start --register` を実行してください。"}}
            if draft["written"] != app:
                raise ValueError("回答が変わりました。もう一度 --finish で登録用ファイルを作り直してください。")
            execute(folder, db, argparse.Namespace(command="register", file=target_folder / "profile.json"))
            ids = [execute(folder, db, argparse.Namespace(command="release", file=target_folder / name))["id"]
                   for name in releases]
            save_config(db, "settings", {**draft, "registered": ids})
            return {"start": {**guide.report(draft), "state": "registered", "releases": ids,
                              "next": f"ストア画面でアプリを作ったら `store-ids {app}` で不足しているIDと確認場所を表示し、`--values-json` で登録します。続きは `resume <ID>` と `kickoff <ID>` で進めます。"}}
        return {"start": guide.report(draft)}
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
            check = folder / f".store-ids-{args.app}.json"
            check.write_text(json.dumps({**updated, "targets": {
                platform: {key: value for key, value in target.items() if key != "platform"}
                for platform, target in updated["targets"].items()}}))
            try:
                updated = profile_from(check)
            finally:
                check.unlink(missing_ok=True)
            before = {platform: intake_identity(target) for platform, target in profile["targets"].items()}
            after = {platform: intake_identity(target) for platform, target in updated["targets"].items()}
            save_config(db, "profiles", updated)
            carried = []
            for row in list(db.execute("SELECT data FROM releases")):
                release = json.loads(row["data"])
                platform = release["platform"]
                if release["app"] != args.app or before.get(platform) == after.get(platform):
                    continue
                # Filling an ID that was unknown is not a different store target, so saved answers stay valid.
                if release.get("registration_identity", before[platform]) == before[platform]:
                    release["registration_identity"] = after[platform]
                    if release.get("intake", {}).get("identity") == before[platform]:
                        release["intake"]["identity"] = after[platform]
                    save_config(db, "releases", release)
                    carried.append(release["id"])
            return {"store_ids": {"app": args.app, "platforms": guide.id_guide(updated), "releases_updated": carried,
                                  "next": "`preflight <ID>` で、残りの不足項目を確認してください。"}}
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
            return {"doctor": {"platforms": [release["platform"]], "checks": tool_checks([release["platform"]], target, profile["targets"])}}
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
                          "lead_times": lead_times(release["platform"], saved_conditions(db, target, release))})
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
            for row in list(db.execute("SELECT id FROM releases ORDER BY id")):
                try:
                    batch.append(execute(folder, db, argparse.Namespace(**{**vars(args), "id": row["id"]}))["resume"])
                except (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.TimeoutExpired) as exc:
                    message = str(exc) if isinstance(exc, ValueError) else "案件の登録・設定を確認してください。"
                    batch.append({"id": row["id"], "state": "unconfirmed", "message": message})
            pending = db.execute("SELECT data FROM settings WHERE id = ?", (guide.DRAFT_ID,)).fetchone()
            draft = json.loads(pending["data"]) if pending else {}
            return {"releases": batch, **({"start": "初回ガイドが途中です。`start` で続きから答えられます。"}
                                          if draft and not draft.get("registered") else {})}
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
                if not supplied & {"regions", "region_scope"}:
                    preserve.update(("regions", "region_scope"))
                release.update({key: previous[key] for key in preserve | {"intake", "qa_gaps"} if key in previous})
            elif not supplied & {"regions", "region_scope"} and release["track"] == "production" and release_defaults(db) == WORLDWIDE:
                release["region_scope"] = WORLDWIDE
            release["registration_identity"] = identity
            save_config(db, "releases", release)
        target = profile["targets"][release["platform"]]
        return {"id": release["id"], "intake": checklist(release, target),
                "environment": environment_checks(folder, profile, target, release)}
    if command == "prepare" and not args.id:
        batch = []
        for row in list(db.execute("SELECT id FROM releases ORDER BY id")):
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
        return snapshot(db, profile, release)[0]
    with (nullcontext() if already_locked else lock(folder / (profile["id"] + ".lock"))):
        release = fetch(db, "releases", args.id)
        profile = fetch(db, "profiles", release["app"])
        target = profile["targets"][release["platform"]]
        if not registration_matches(release, target):
            if command == "intake" and args.answers_json is None and not getattr(args, "reuse", None):
                return {"intake": checklist(release, target), "store_conditions": conditions_report(release, {}), "error": REGISTRATION_CHANGED}
            if command != "preflight" or args.store:
                raise ValueError(REGISTRATION_CHANGED)
        if command == "resume":
            return resume_release(db, profile, release, args, folder)
        if command == "approval-packet":
            return approval_packet(db, profile, release, args.action, args.baseline)
        if command == "record-readback":
            return {"readbacks": record_identity(db, target, release, args)}
        if command == "review-finding":
            return review_finding(db, profile, release, args)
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
                return {"intake": observed_intake(release, target, conditions), "store_conditions": conditions_report(release, conditions)}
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
            return {"intake": checklist(release, target), **result}
        if command == "review-contact":
            from stores import Apple, review_contact_from_env
            if release["platform"] not in ("ios", "macos") or release["track"] != "production":
                raise ValueError("Appleの本番トラックの対象版を選んでください。")
            contact = review_contact_from_env()
            return Apple(target).sync_review_contact(release, contact)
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
            return record_rejection(db, release, args.guideline, args.note)
        if command == "apple-declarations":
            from stores import Apple, apple_declarations_from_pack
            if release["platform"] not in ("ios", "macos") or release["track"] != "production":
                raise ValueError("Appleの本番トラックの対象版を選んでください。")
            answers, adapter = apple_declarations_from_pack(release), Apple(target)
            return {"age_rating": adapter.sync_age_rating(release, answers["ageRating"]),
                    "export_compliance": adapter.sync_build_encryption(release, answers["usesNonExemptEncryption"])}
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
            audit(db, profile, release)
            return snapshot(db, profile, release)[0]
        if command == "build":
            return build(db, profile, release)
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
        from stores import Apple, Google, play_listing
        state, keys = snapshot(db, profile, release)
        android = release["platform"] == "android"
        if command == "draft" and android and (not target.get("play_staging") or release["track"] == "production"):
            require_ready(state, {item["name"] for item in state["checks"]} - {"screenshots", "metadata"})
            return {"state": "console_required", "console": state["console"], "images": state["images"],
                    "metadata": release["metadata"], "bundle": target["bundle"], "track": release["track"],
                    "version": release["version"], "build": release["build"],
                    "listing": {locale: play_listing(release["metadata"], locale) for locale in target["locales"]}}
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
            if remote["state"] != "PREPARE_FOR_SUBMISSION":
                raise ValueError("App Store Connectで対象版の編集可能な下書きを確認してください。")
            sha = next(item["sha256"] for item in state["checks"] if item["name"] == "artifact")
            known = history(db, release, "upload-build")
            if known and known[0]["digest"] != sha:
                raise ValueError("同じビルド番号で異なる成果物の投入履歴があります。ビルド番号を更新してください。")
            existing = adapter.available_build(release, remote["platform"])
            if existing:
                if not known:
                    raise ValueError("同じ版・ビルド番号がストアにあります。公式画面で成果物を照合してください。")
                if existing["attributes"].get("processingState") != "VALID":
                    return {"state": "processing", "build": release["build"]}
                if remote["build"] and remote["build"] != release["build"]:
                    raise ValueError("対象版に別のビルドが紐づいています。App Store Connectで確認してください。")
                if not remote["build"]:
                    adapter.bind_build(remote["version_id"], existing["id"])
                readback = adapter.status(release)
                if readback["build_id"] != existing["id"]:
                    raise ValueError("ストアのビルド紐づけを読み戻せません。")
                save_operation(db, release, "upload-build", sha, "verified", {})
                return {"state": "build_verified", "build": release["build"], "remote": readback}
            if known:
                raise ValueError("Transporterの送信結果が未確定です。App Store Connectのビルド処理を照会してください。")
            argv = adapter.transporter(path)
            if digest(path) != sha:
                raise ValueError("投入前に成果物が変更されました。")
            save_operation(db, release, "upload-build", sha, "running", {})
            result = run(argv, timeout=3600)
            if result.returncode:
                save_operation(db, release, "upload-build", sha, "unknown", {})
                raise ValueError("Transporterの送信結果を確認できません。対象版のストア状態を照会してください。")
            save_operation(db, release, "upload-build", sha, "requested", {})
            return {"state": "processing", "build": release["build"]}
        if command == "draft":
            required = {"screenshots", "metadata", "account", "account_setup"}
            require_ready(state, set(item["name"] for item in state["checks"]) - required)
            if release["platform"] == "android":
                require_ready(state, {"device", "declarations", "checklist", "storefront", "qa", "publication", "conditions", "build_preflight"})
                artifact = next(item["sha256"] for item in state["checks"] if item["name"] == "artifact")
                edit_key = fingerprint([target, keys, artifact])
                prior = history(db, release, "play-edit")
                if prior and (prior[0]["state"] == "opening" or prior[0]["digest"] != edit_key):
                    raise ValueError("既存の編集中のPlay変更を、公式画面と照合してください。")
                if prior:
                    edit = json.loads(prior[0]["data"])["edit"]
                else:
                    adapter.status(release)
                    save_operation(db, release, "play-edit", edit_key, "opening", {})
                    edit = adapter.new_edit()
                    if not isinstance(edit, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", edit):
                        raise ValueError("Playが返した編集IDを確認できません。")
                    save_operation(db, release, "play-edit", edit_key, "open", {"edit": edit})
                result = adapter.stage_edit(edit, release, state["images"], target["locales"], artifact)
                save_operation(db, release, "play-edit", edit_key, "validated", {"edit": edit})
                return result
            result = adapter.sync_draft(release, state["images"])
            save_operation(db, release, "listing-draft", fingerprint([readback_scope(target), keys["metadata"], state["images"]]),
                           "verified", {})
            if release["track"] == "production":
                result = {**result, **sync_apple_terms(adapter, release), **sync_apple_pack(adapter, release)}
            return result
        if command == "review-draft":
            if release["platform"] == "android":
                raise ValueError("Play ConsoleのPublishing overviewで変更の範囲を確認してください。")
            require_ready(state, {"intake_production", "publication"})
            remote = adapter.status(release)
            if remote.get("build") != release["build"] or remote["state"] not in {"PREPARE_FOR_SUBMISSION", "READY_FOR_REVIEW"}:
                raise ValueError("App Store Connectで対象版とビルドの下書きを確認してください。")
            result = adapter.review_draft(remote, create=True)
            save_operation(db, release, "review-draft", fingerprint([readback_scope(target), keys["storefront"]]), "verified", {})
            return {"draft": result}
        deferred = getattr(args, "save_approval", None)
        return dispatch_store(db, release, command, adapter, state, keys, deferred or getattr(args, "approve", None), target,
                              save_approval=bool(deferred), use_approval=getattr(args, "use_approval", False))


def main():
    args = parse()
    try:
        with database(args.workspace.resolve()) as db:
            result = execute(args.workspace.resolve(), db, args)
        print(encoded(result))
        return 0
    except Blocked as exc:
        print(encoded({"error": str(exc), "details": exc.result}))
    except subprocess.TimeoutExpired:
        print(encoded({"error": "登録された処理が時間内に完了しませんでした。実行状況を確認してください。"}))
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
        print(encoded({"error": message}))
    except (ValueError, KeyError, OSError, TypeError, AttributeError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else "設定・ファイル・ツールまたはストア応答を確認してください。"
        if isinstance(exc, OSError) and exc.filename:
            message += f" 対象：{exc.filename}"
        print(encoded({"error": message}))
    except Exception as exc:
        # 呼び出し元は常にJSONを読む。例外の本文は秘密値を含み得るので、種類と発生位置だけを出す。
        traceback.print_tb(exc.__traceback__)
        print(encoded({"error": f"想定外のエラーで中断しました（{type(exc).__name__}）。"
                                "ストアへの操作中だった場合は、再実行の前に状態を再照会してください。"}))
    return 1


if __name__ == "__main__":
    sys.exit(main())
