"""One local run for trusted projects with the bilingual npm/Chrome template."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from chrome_listing import prepare


def rehearse(args):
    from chrome_trial import inspect

    repo = args.repo.resolve()
    parent = args.output_parent.resolve()
    if parent == repo or repo in parent.parents:
        raise ValueError("出力先はリポジトリの外にしてください。")
    output = Path(tempfile.mkdtemp(prefix="chrome-trial-", dir=parent))
    print(output, flush=True)
    qa = Path(__file__).with_name("chrome_qa.py")
    with (output / "qa.log").open("x", encoding="utf-8") as log:
        subprocess.run([sys.executable, str(qa), str(repo), str(output), "--minimum-chrome", str(args.minimum_chrome)],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    source, = output.glob("chrome-qa-*")
    archive, = (source / "dist").glob("*.zip")
    candidate = inspect(source, archive)
    fields = prepare(source, args.visibility, args.regions, args.price)
    packet = json.dumps({"package": candidate, "dashboard": fields}, ensure_ascii=False, indent=2)
    if "@" in packet:
        raise ValueError("アドレスを含む原稿は出力できません。")
    (output / "trial.json").write_text(packet + "\n", encoding="utf-8")
    print(output / "trial.json")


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
