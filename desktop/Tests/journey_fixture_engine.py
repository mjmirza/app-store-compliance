#!/usr/bin/env python3
"""UIチェック専用。本物の配信エンジンの出力に、架空の journey を重ねる。

保存先に journey-fixture.json がある間だけ差し替え、なければ本物の出力をそのまま返す。
ui-delay がある間は応答を遅らせ、実行中の表示を確認できるようにする。
list-fault.json がある間は、`list` の応答をその中身にする。一覧を読めないときの表示を確認する。
go-fixture.json・submit-fixture.json・start-fixture.json がある間は、`go`・`submit`・`start` の応答をその中身にし、
受けた引数を calls.jsonl に残す。実際のビルドやストアへの送信、設定の保存はしない。
アプリは `worker` で常駐させて使うので、同じ約束（最初の1行が合図、1要求に1行の応答）で答える。
要求ごとに本物のエンジンを単発で動かすので、常駐側の状態は持ち越さない。
"""
import json
from pathlib import Path
import subprocess
import sys
import time

argv = sys.argv[1:]
workspace = Path(argv[argv.index("--workspace") + 1])
real = Path(__file__).with_name("launchtower_engine.py")
fixture = workspace / "journey-fixture.json"
list_fault = workspace / "list-fault.json"


def overlay(output):
    try:
        document = json.loads(output)
        releases = document.get("releases", []) + ([document["resume"]] if document.get("resume") else [])
        # 操作後の status は一覧の中ではなく、版そのものを返す。
        if document.get("workflow"):
            releases.append(document)
        for release in releases:
            workflow = release.get("workflow")
            if not workflow:
                continue
            if fixture.exists():
                journey = json.loads(fixture.read_text())
                workflow["journey"] = {phase: journey for phase in workflow["phases"]}
                # 表示する工程を指定できる（その工程を持つ版だけ）。
                if journey.get("phase") in workflow["phases"]:
                    workflow["default_phase"] = journey["phase"]
            else:
                workflow.pop("journey", None)
        return json.dumps(document, ensure_ascii=False).encode()
    except (ValueError, AttributeError):
        return output


def run(arguments, stdin=None):
    if (workspace / "ui-delay").exists():
        time.sleep(3)
    if arguments == ["list"] and list_fault.exists():
        return list_fault.read_bytes(), 0
    answer = workspace / f"{arguments[0]}-fixture.json" if arguments and arguments[0] in ("go", "submit", "start") else None
    if answer and answer.exists():
        with open(workspace / "calls.jsonl", "a") as calls:
            calls.write(json.dumps(arguments) + "\n")
        return answer.read_bytes(), 0
    result = subprocess.run([sys.executable, str(real), "--workspace", str(workspace), *arguments],
                            capture_output=True, stdin=stdin)
    sys.stderr.buffer.write(result.stderr)
    return overlay(result.stdout), result.returncode


def one_line(output):
    try:
        return json.dumps(json.loads(output), ensure_ascii=False).encode()
    except ValueError:
        return json.dumps({"error": "UIチェック用エンジンの応答を読めません。"}, ensure_ascii=False).encode()


if argv[argv.index("--workspace") + 2:] == ["worker"]:
    answers = sys.stdout.buffer
    answers.write(b'{"worker": "launchtower", "protocol": 1}\n')
    answers.flush()
    for raw in sys.stdin.buffer:
        if not raw.endswith(b"\n"):
            break
        if not raw.strip():
            continue
        try:
            arguments = json.loads(raw)["args"]
            output, _ = run([str(item) for item in arguments], stdin=subprocess.DEVNULL)
        except (ValueError, KeyError, TypeError):
            output = json.dumps({"error": "要求を読めません。"}).encode()
        answers.write(one_line(output) + b"\n")
        answers.flush()
    sys.exit(0)

output, code = run(argv[argv.index("--workspace") + 2:])
sys.stdout.buffer.write(output)
sys.exit(code)
