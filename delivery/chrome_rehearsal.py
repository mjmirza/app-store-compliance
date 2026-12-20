"""One local run for trusted projects with the bilingual npm/Chrome template."""
import argparse
import json
from pathlib import Path
from urllib.parse import quote
import subprocess
import sys
import tempfile

from chrome_listing import prepare


def rehearse(args, *, announce=print):
    from chrome_trial import inspect

    repo = args.repo.resolve()
    parent = args.output_parent.resolve()
    if parent == repo or repo in parent.parents:
        raise ValueError("出力先はリポジトリの外にしてください。")
    output = Path(tempfile.mkdtemp(prefix="chrome-trial-", dir=parent))
    if announce:
        announce(output, flush=True)
    qa = Path(__file__).with_name("chrome_qa.py")
    with (output / "qa.log").open("x", encoding="utf-8") as log:
        try:
            subprocess.run([sys.executable, str(qa), str(repo), str(output), "--minimum-chrome", str(args.minimum_chrome)],
                           stdout=log, stderr=subprocess.STDOUT, check=True)
        except subprocess.CalledProcessError as exc:
            raise ValueError(f"QA を中止しました。ログ {output / 'qa.log'}") from exc
    source, = output.glob("chrome-qa-*")
    archive, = (source / "dist").glob("*.zip")
    candidate = inspect(source, archive)
    fields = prepare(source, args.visibility, args.regions, args.price)
    packet = json.dumps({"package": candidate, "dashboard": fields}, ensure_ascii=False, indent=2)
    if "@" in packet:
        raise ValueError("アドレスを含む原稿は出力できません。")
    (output / "trial.json").write_text(packet + "\n", encoding="utf-8")
    if announce:
        announce(output / "trial.json")
    return output, source, archive


def run_parent(workspace):
    # Some npm checks pass URL.pathname directly to Node, including encoded spaces.
    if quote(str(workspace)) == str(workspace):
        return workspace / "chrome-runs"
    return Path.home() / ".launchtower" / "chrome-runs"


def prepare_run(repo, workspace, *, create_new=False, standalone=False):
    """QA and prepare one browser invocation. Only the signed-in browser can execute it."""
    from chrome_draft import browser_script
    from chrome_qa import STEPS

    repo = repo.resolve()

    def git(folder, *args):
        return subprocess.check_output(["git", *args], cwd=folder, text=True, stderr=subprocess.DEVNULL).strip()

    def clean_head(folder):
        head = git(folder, "rev-parse", "HEAD")
        if Path(git(folder, "rev-parse", "--show-toplevel")).resolve() != folder or git(
                folder, "status", "--porcelain", "--untracked-files=normal"):
            raise ValueError("未コミット変更のないプロジェクトのルートを指定してください。")
        return head

    try:
        revision = clean_head(repo)
        manifest = json.loads(git(repo, "show", "HEAD:extension/manifest.json"))
    except subprocess.CalledProcessError as exc:
        raise ValueError("extension/manifest.json を含む Git プロジェクトを指定してください。") from exc
    major = manifest["minimum_chrome_version"].split(".")[0]
    if not major.isascii() or not major.isdecimal():
        raise ValueError("最低対応版 Chrome のメジャー番号を確認してください。")
    minimum = workspace / "chrome-browsers" / major / "chrome"
    if not minimum.is_file():
        raise ValueError(f"最低対応版 Chrome の実行ファイルまたはリンクが必要です。{minimum}")
    parent = run_parent(workspace)
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    args = argparse.Namespace(repo=repo, output_parent=parent, minimum_chrome=minimum,
                              visibility="public", regions="all", price="free")
    output, source, archive = rehearse(args, announce=None)
    try:
        if clean_head(repo) != revision or git(source, "rev-parse", "HEAD") != revision or git(
                source, "status", "--porcelain", "--", "extension", "store"):
            raise ValueError("QA 中に HEAD または掲載素材・拡張機能が変わりました。")
    except subprocess.CalledProcessError as exc:
        raise ValueError("QA 後の Git 状態を確認できません。") from exc
    qa = dict(commit=revision, steps=list(STEPS), minimum_chrome=major, state="passed")
    draft = browser_script(source, archive, evidence_dir=output / "chrome-evidence", upload_images=True,
                           apply_privacy=True, apply_distribution="public-all-free", create_new=create_new, qa=qa,
                           standalone=standalone)
    return {"qa": dict(qa, log=str(output / "qa.log"), packet=str(output / "trial.json")),
            "chrome_draft": draft, "state": "browser_pending"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="信頼済み npm プロジェクトの HEAD で QA・ZIP 照合・掲載原稿の準備を行います。")
    parser.add_argument("repo", type=Path)
    parser.add_argument("output_parent", type=Path)
    parser.add_argument("--minimum-chrome", type=Path, required=True)
    parser.add_argument("--visibility", required=True, choices=["public", "private", "unlisted"])
    parser.add_argument("--regions", required=True, choices=["all"])
    parser.add_argument("--price", required=True, choices=["free"])
    try:
        rehearse(parser.parse_args())
    except (ImportError, subprocess.CalledProcessError, KeyError, OSError, ValueError, TypeError) as exc:
        parser.error(f"試運転を中断しました。出力先の qa.log と入力を確認してください。{exc}")
