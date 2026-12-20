"""Prepare a draft-only browser run for a verified local Chrome extension."""
import json
import re
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import chrome_listing
import chrome_trial


STORE_PACKAGE_METADATA = {"_metadata/", "_metadata/verified_contents.json"}
STORE_UPDATE_URL = "https://clients2.google.com/service/update2/crx"


def verify_draft_crx(archive, downloaded):
    """Compare the ZIP payload of a dashboard CRX, without extracting files."""
    with open(downloaded, "rb") as content:
        compare_package(archive, content)


def compare_package(archive, downloaded):
    try:
        downloaded.seek(0)
        if downloaded.read(8) != b"Cr24\x03\x00\x00\x00":
            raise ValueError("ダッシュボードから取得した CRX3 を指定してください。")
        with ZipFile(archive) as expected, ZipFile(downloaded) as actual:
            names = set(expected.namelist())
            actual_names = set(actual.namelist())
            if (names & STORE_PACKAGE_METADATA or len(actual_names) != len(actual.namelist())
                    or actual_names - STORE_PACKAGE_METADATA != names):
                raise ValueError("CRX のファイル一覧が ZIP と一致しません。")
            for name in names - {"manifest.json"}:
                if (expected.getinfo(name).file_size != actual.getinfo(name).file_size
                        or expected.read(name) != actual.read(name)):
                    raise ValueError("CRX のファイル内容が ZIP と一致しません。")
            source = json.loads(expected.read("manifest.json"))
            if actual.getinfo("manifest.json").file_size > expected.getinfo("manifest.json").file_size + 65536:
                raise ValueError("CRX の manifest が ZIP と一致しません。")
            manifest = json.loads(actual.read("manifest.json"))
            if "update_url" not in source and manifest.get("update_url") == STORE_UPDATE_URL:
                del manifest["update_url"]
            if source != manifest:
                raise ValueError("CRX の manifest が ZIP と一致しません。")
    except (BadZipFile, RuntimeError, NotImplementedError, UnicodeError) as exc:
        raise ValueError("ダッシュボードの CRX を読み取れません。") from exc


def browser_script(repo, archive, publisher=None, item=None, resume_revision=None, resume_crx=None, evidence_dir=None,
                   *, upload_images=False, apply_privacy=False, apply_distribution=None, create_new=False, qa=None, standalone=False):
    if create_new and any(v is not None for v in (publisher, item, resume_revision, resume_crx)):
        raise ValueError("初回作成と ID 指定・再開は併用できません。")
    if (publisher is None) != (item is None):
        raise ValueError("投稿者 ID とアイテム ID は両方指定するか、両方省略してください。")
    if publisher is not None and not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", publisher):
        raise ValueError("ダッシュボードの投稿者 ID を指定してください。")
    if item is not None and not re.fullmatch(r"[a-p]{32}", item):
        raise ValueError("ダッシュボードの拡張機能 ID を指定してください。")
    if resume_revision is not None and not re.fullmatch(r"[0-9]+", resume_revision):
        raise ValueError("アップロード後に記録したパッケージのリビジョン番号を指定してください。")
    package = chrome_trial.inspect(repo, archive)
    if resume_crx is not None:
        if resume_revision is None:
            raise ValueError("--resume-crx には --resume-revision も指定してください。")
        verify_draft_crx(archive, resume_crx)
    fields = chrome_listing.prepare(repo, "public", "all", "free")
    if fields["category_proposal"] != "Art & Design":
        raise ValueError("実ストアで確認済みのカテゴリは Art & Design です。")
    plan = {
        "publisher": publisher, "item": item, "resumeRevision": resume_revision,
        "package": package,
        "listing": {locale: {**{k: entry[k] for k in ("name", "summary", "description")},
                            "screenshotCount": len(entry["screenshots"])}
                    for locale, entry in fields["listing"].items()},
        "privacy": {k: fields["privacy"][k] for k in ("purpose", "policy", "justifications", "selected")},
    }
    if create_new:
        plan["createNew"] = True
    if upload_images:
        images = {key: fields[key] for key in ("icon", "promo") if key in fields}
        images.update({locale: entry["screenshots"] for locale, entry in fields["listing"].items()})
        store = repo.resolve() / "store"
        if any(store not in Path(path).parents for path in
               [images["icon"], *images["ja"], *images["en"], *([images["promo"]] if "promo" in images else [])]):
            raise ValueError("store/ 外の画像は送信できません。")
        plan["images"] = images
    if apply_privacy:
        if fields["privacy"]["remote_code"] != "No, I am not using remote code.":
            raise ValueError("リモートコードの申告を確認してください。")
        plan["applyPrivacy"] = True
    if apply_distribution is not None:
        if apply_distribution != "public-all-free":
            raise ValueError("一般公開・全地域・無料の配布設定だけに対応しています。")
        plan["distribution"] = fields["distribution"]
    script = Path(__file__).with_name("chrome_draft_browser.js").read_text(encoding="utf-8")
    from chrome_draft_compare import start_comparison
    from chrome_draft_evidence import prepare
    audit = prepare(evidence_dir or archive.resolve().parent / "chrome-evidence", item, package, resume_revision is not None,
                    qa=qa, create=create_new, images=upload_images, privacy=apply_privacy, distribution=apply_distribution is not None)
    plan["comparisonUrl"] = start_comparison(package, audit, lifetime=2100 if standalone else 300)
    if standalone:
        return {"evidence": audit["path"], "plan": plan}
    script = script.removeprefix("module.exports = ")
    return {"evidence": audit["path"], "version": package["version"], "sha256": package["sha256"],
            "browser_script": f"await ({script.strip()})(cua, agent, {json.dumps(plan, ensure_ascii=False)}, nodeRepl.write)"}
