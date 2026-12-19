"""Prepare a draft-only browser run for a verified local Chrome extension."""
import json
import re
from pathlib import Path

import chrome_listing
import chrome_trial


def browser_script(repo, archive, publisher, item, resume_revision=None):
    if not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", publisher):
        raise ValueError("ダッシュボードの投稿者 ID を指定してください。")
    if not re.fullmatch(r"[a-p]{32}", item):
        raise ValueError("ダッシュボードの拡張機能 ID を指定してください。")
    if resume_revision is not None and not re.fullmatch(r"[0-9]+", resume_revision):
        raise ValueError("アップロード後に記録したパッケージのリビジョン番号を指定してください。")
    package = chrome_trial.inspect(repo, archive)
    fields = chrome_listing.prepare(repo, "public", "all", "free")
    if fields["category_proposal"] != "Art & Design":
        raise ValueError("実ストアで確認済みのカテゴリは Art & Design です。")
    plan = {
        "publisher": publisher, "item": item, "resumeRevision": resume_revision,
        "package": package, "listing": fields["listing"], "privacy": fields["privacy"],
    }
    script = Path(__file__).with_name("chrome_draft_browser.js").read_text(encoding="utf-8")
    return {"version": package["version"], "sha256": package["sha256"],
            "browser_script": f"await ({script.strip()})(cua, agent, {json.dumps(plan)}, nodeRepl.write)"}
