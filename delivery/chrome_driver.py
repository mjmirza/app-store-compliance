"""Run the reviewed dashboard driver with a separate browser profile and QA evidence."""
import json
from pathlib import Path
import subprocess
import tempfile

import chrome_rehearsal
from chrome_draft_evidence import PAGES

VERSION = "1.64.1"
INTEGRITY = "sha512-BC4s8y6SEVA6Q1rSxZTto8hI1KUI3xXlHGZgvGqP4IqPdI/a6FX9H29IDNz7vKo9l21b6LfYosScPL6M3xxyDQ=="


def install_driver(directory):
    # Never load dashboard automation from the extension's npm scripts or node_modules.
    package = {"name": "launch-tower-driver", "private": True, "dependencies": {"playwright-core": VERSION}}
    lock = {"lockfileVersion": 3, "packages": {"": package, "node_modules/playwright-core": {
        "version": VERSION, "integrity": INTEGRITY,
        "resolved": f"https://registry.npmjs.org/playwright-core/-/playwright-core-{VERSION}.tgz"}}}
    for name, data in [("package.json", package), ("package-lock.json", lock)]:
        (directory / name).write_text(json.dumps(data))
    try:
        subprocess.run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund", "--prefer-offline"],
                       cwd=directory, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=120)
    except subprocess.SubprocessError as exc:
        raise ValueError("Chrome 操作用 Playwright の準備に失敗しました。npm の接続を確認してください。") from exc
    return directory / "node_modules/playwright-core"


def result(prepared, exit_code):
    draft = prepared["chrome_draft"]
    path = Path(draft["evidence"])
    record = json.loads(path.read_text())
    package = draft["plan"]["package"]
    qa = prepared["qa"]
    passed = (exit_code == 0 and record.get("state") == "draft_verified"
              and record.get("preflight") == "passed" and record.get("readback") is True
              and record.get("crx_matched") is True and record.get("zip_sha256") == package["sha256"]
              and record.get("version") == package["version"] and record.get("item")
              and record.get("mode") == ("create" if draft["plan"].get("createNew") else "upload")
              and record.get("qa", {}).get("commit") == qa["commit"]
              and set(record.get("pages", [])) == PAGES and record.get("issues") == []
              and record.get("differences") == 0 and record.get("submitted") is False
              and record.get("published") is False)
    state = "draft_verified" if passed else "attention"
    if exit_code == 2 or record.get("state") == "owner_action":
        state = "owner_action"
    response = dict(state=state, qa=qa, evidence=str(path), draft=record)
    if not passed:
        response["next"] = {2: "専用 Chrome のログインを確認してください。",
                            3: "Google Chrome が利用可能で、専用プロファイルが使用中でないことを確認してください。"
                            }.get(exit_code, "再送せず下書きと検査記録を確認してください。")
    return (0 if passed else 1), response


def execute(repo, workspace, *, create_new=False):
    profile = workspace / "chrome-store-profile"
    if profile.is_symlink() or profile.resolve().is_relative_to(repo.resolve()):
        raise ValueError("専用ブラウザの保存先を確認してください。")
    with tempfile.TemporaryDirectory(prefix="lt-browser-") as temp:
        driver = install_driver(Path(temp))
        prepared = chrome_rehearsal.prepare_run(repo, workspace, create_new=create_new, standalone=True)
        profile.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            completed = subprocess.run(["node", str(Path(__file__).with_suffix(".cjs")), str(driver), str(profile)],
                                       input=json.dumps(prepared["chrome_draft"]["plan"]).encode(),
                                       stdout=subprocess.DEVNULL, timeout=2070)
            code = completed.returncode
        except subprocess.TimeoutExpired:
            code = 1
        return result(prepared, code)
