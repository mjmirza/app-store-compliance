"""Local draft audit records. Never persist dashboard text, URLs or account details."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile

STAGES = {"account", "create", "upload", "package_comparison", "listing", "readback", "preflight"}
STATES = {"dashboard_required", "owner_action", "stopped", "draft_verified", "draft_saved_with_differences"}
PAGES = {"listing_ja", "listing_en", "privacy", "distribution", "package", "status", "instructions"}
ISSUES = {"alert", "invalid", "required", "warning", "error", "icon", "review_disabled", "review_unknown"}


def write_record(path, record):
    path = Path(path)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
        try:
            json.dump(dict(record, updated=datetime.now(timezone.utc).isoformat()), out, indent=2)
            out.flush()
            os.fsync(out.fileno())
            os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)


def prepare(directory, item, package, resume, *, qa=None, create=False, images=False, privacy=False, distribution=False):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=directory, prefix="draft-", suffix=".json", delete=False) as out:
        path = Path(out.name)
    record = dict(item=item, version=package["version"], zip_sha256=package["sha256"],
                  mode="create" if create else "resume" if resume else "upload", state="pending", crx_matched=False,
                  enabled=dict(images=images, privacy=privacy, distribution=distribution),
                  submitted=False, published=False)
    if qa is not None:
        record["qa"] = qa
    write_record(path, record)
    return dict(path=str(path), record=record)


def finalize(record, data):
    if not isinstance(data, dict) or data.get("state") not in STATES or data.get("stage") not in STAGES:
        raise ValueError("invalid outcome")
    result = dict(record, state=data["state"], stage=data["stage"])
    if "item" in record:
        item = data.get("item", record["item"])
        if item is not None and (not isinstance(item, str) or not re.fullmatch("[a-p]{32}", item)):
            raise ValueError("invalid item")
        if record["item"] and item != record["item"]:
            raise ValueError("item changed")
        if not item and result["state"].startswith("draft_"):
            raise ValueError("missing item")
        result.update(item=item, discovery="automatic" if record["item"] is None else "explicit")
    for key in ("previousRevision", "revision"):
        if key in data:
            if not isinstance(data[key], str) or not re.fullmatch("[0-9]{1,20}", data[key]):
                raise ValueError("invalid revision")
            result[key] = data[key]
    for key in ("saved", "pages", "issues"):
        entries = data[key]
        allowed = {"saved": {"ja", "en", "privacy", "distribution"}, "pages": PAGES,
                   "issues": {p + "." + issue for p in PAGES for issue in ISSUES}}[key]
        if not isinstance(entries, list) or not set(entries) <= allowed:
            raise ValueError("invalid check")
        result[key] = sorted(set(entries))
    images = data.get("imagesAdded", [])
    if not isinstance(images, list) or len(images) > 14 or any(
            not isinstance(key, str) or not re.fullmatch(r"icon|promo|(?:ja|en)[1-5]", key) for key in images):
        raise ValueError("invalid image record")
    result["images_added"] = images
    count = data["differences"]
    if type(count) is not int or not 0 <= count <= 100:
        raise ValueError("invalid difference count")
    result["differences"] = count
    complete = result["state"].startswith("draft_")
    if complete and (not record["crx_matched"] or result["stage"] != "preflight"
                     or not result.get("revision") or set(result["pages"]) != PAGES
                     or (result["state"] == "draft_verified") != (count == 0)):
        raise ValueError("incomplete readback")
    result["readback"] = complete
    result["preflight"] = ("attention" if count or result["issues"] else "passed") if complete else "incomplete"
    return result
