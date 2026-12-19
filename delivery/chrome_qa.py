"""Run the trusted npm project's Chrome QA scripts on a clean local copy of HEAD."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from builds import build_host, wait_for_host

STEPS = ("test", "check", "test:browser", "test:ux", "test:security", "test:compat", "package")


def run_checks(folder, minimum):
    scripts = json.loads((folder / "package.json").read_text(encoding="utf-8"))["scripts"]
    missing = [name for name in STEPS if not scripts.get(name)]
    if missing:
        raise ValueError("不足している npm scripts: " + ", ".join(missing))
    manifest = json.loads((folder / "extension/manifest.json").read_text(encoding="utf-8"))
    major = manifest["minimum_chrome_version"].split(".")[0]
    if not major.isdecimal() or not minimum.is_file() or not os.access(minimum, os.X_OK):
        raise ValueError("minimum_chrome_version と最低対応版 Chrome の実行ファイルを確認してください。")
    subprocess.run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=folder, check=True)
    for name in STEPS:
        env = os.environ.copy()
        if name == "test:compat":
            print(f"Chrome {major} 互換性テスト（版の一致はテスト内で検証）", flush=True)
            env["CHROME_EXECUTABLE"] = str(minimum.resolve())
        subprocess.run(["npm", "run", name], cwd=folder, env=env, check=True)


def main():
    parser = argparse.ArgumentParser(description="信頼できるプロジェクト専用。HEAD の npm scripts を別フォルダで実行します。")
    parser.add_argument("repo", type=Path)
    parser.add_argument("output_parent", type=Path)
    parser.add_argument("--minimum-chrome", type=Path, required=True)
    args = parser.parse_args()
    repo = args.repo.resolve()
    parent = args.output_parent.resolve()
    if repo == parent or repo in parent.parents:
        parser.error("出力先にはリポジトリの外のフォルダを指定してください。")
    wait_for_host(600)
    with build_host(repo, [("Chrome QA", parent)]):
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
        folder = Path(tempfile.mkdtemp(prefix="chrome-qa-", dir=parent))
        print(f"対象 HEAD {revision} / {folder}", flush=True)
        subprocess.run(["git", "clone", "--quiet", "--no-hardlinks", "--no-checkout", "--", str(repo), str(folder)], check=True)
        subprocess.run(["git", "checkout", "--quiet", "--detach", revision], cwd=folder, check=True)
        run_checks(folder, args.minimum_chrome)
        archives = list((folder / "dist").glob("*.zip"))
        if len(archives) != 1:
            raise ValueError("dist/ に提出候補 ZIP が1つ必要です。")
        print(archives[0])


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc)) from None
