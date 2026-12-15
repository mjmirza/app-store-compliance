"""Build once, keep and run the drawing helper of `screenshot-compose` (compose_render.swift). Standard library only.

The helper is compiled on this Mac the first time it is needed, with `/usr/bin/xcrun swiftc`, into the Launch Tower workspace
(`tools/compose-render-<first 16 hex of the source's SHA-256>`), so a changed source gets a new file and an old one is
never run against a new layout. Before compiling it checks, as `build` does, that the Mac's memory pressure is normal and
no other build is running, and never stops another process. Every call is an argument list with a timeout and no shell:
the request goes in on standard input and the answer comes back on standard output. It sends nothing over the network.

Unit tests replace `Helper` (or its `_call`), so they run without macOS; the checks only a real Mac can answer are listed
in docs/SCREENSHOT-COMPOSE.md."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import builds

SOURCE = Path(__file__).with_name("compose_render.swift")
PROTOCOL = 4
XCRUN = "/usr/bin/xcrun"
BUILD_TIMEOUT = 300
CALL_TIMEOUT = 180
FREE_BYTES = 512 * 1024**2


def source_digest():
    return hashlib.sha256(SOURCE.read_bytes()).hexdigest()[:16]


def version():
    """What a composed picture records as the helper that drew it: the protocol and the source digest."""
    return f"compose-render/{PROTOCOL}/{source_digest()}"


def binary_path(workspace):
    return Path(workspace) / "tools" / f"compose-render-{source_digest()}"


def build(workspace):
    """The path of the compiled helper, compiled now when this Mac does not have it yet."""
    target = binary_path(workspace)
    if target.is_file() and os.access(target, os.X_OK):
        return target
    if sys.platform != "darwin":
        raise ValueError("screenshot-compose の描画は macOS でだけ動きます（Core Graphics と Core Text を使います）。")
    if not Path(XCRUN).exists() or not _xcrun_finds_swiftc():
        raise ValueError("描画の補助プログラムを作れません: swiftc が見つかりません。Xcode か Command Line Tools が必要です"
                         "（`xcode-select --install`。ダウンロードを伴うので、入れる前に本人に確認してください）。")
    for problem in (builds.memory_problem(), builds.running_build_problem()):
        if problem:
            raise problem
    tools = target.parent
    tools.mkdir(parents=True, exist_ok=True)
    if builds.disk_for(tools)[1] < FREE_BYTES:
        raise ValueError(f"作業フォルダのボリュームの空きが少ないため、描画の補助プログラムを作りません: {tools}")
    with builds.lock(tools / ".compose-render.lock"):
        if target.is_file() and os.access(target, os.X_OK):
            return target
        partial = tools / f".{target.name}.{os.getpid()}.partial"
        try:
            done = builds.run([XCRUN, "swiftc", "-O", "-o", str(partial), str(SOURCE)], timeout=BUILD_TIMEOUT)
        except subprocess.TimeoutExpired:
            partial.unlink(missing_ok=True)
            raise ValueError(f"描画の補助プログラムのコンパイルが{BUILD_TIMEOUT}秒で終わりませんでした。") from None
        if done.returncode or not partial.is_file():
            partial.unlink(missing_ok=True)
            tail = (done.stderr or b"").decode(errors="replace").strip().splitlines()[-8:]
            raise ValueError("描画の補助プログラムをコンパイルできませんでした。\n" + "\n".join(tail))
        partial.chmod(0o755)
        os.replace(partial, target)
    return target


def _xcrun_finds_swiftc():
    try:
        return not builds.run([XCRUN, "--find", "swiftc"], timeout=30).returncode
    except (OSError, subprocess.TimeoutExpired):
        return False


class Helper:
    """The compiled helper, called once per request."""

    def __init__(self, workspace):
        self.path = build(workspace)
        self.version = version()

    def _call(self, mode, request):
        try:
            done = _feed(self.path, mode, request)
        except subprocess.TimeoutExpired:
            raise ValueError(f"描画の補助プログラムが{CALL_TIMEOUT}秒で終わりませんでした（{mode}）。") from None
        if done.returncode:
            message = (done.stderr or b"").decode(errors="replace").strip() or f"終了コード {done.returncode}"
            raise ValueError(f"描画の補助プログラムが止まりました（{mode}）: {message}")
        return done.stdout

    def measure(self, items):
        """[{widths, ascent, descent, fonts, missing, fallback}] for [{font, size, language, texts}]."""
        answer = json.loads(self._call("measure", {"items": items}).decode())
        found = answer.get("items")
        if not isinstance(found, list) or len(found) != len(items):
            raise ValueError("描画の補助プログラムの測定結果が依頼と合いません。")
        return found

    def segment(self, items):
        """[[words of each text]] for [{language, texts}]: the pieces that make up each text, from the system tokenizer."""
        answer = json.loads(self._call("segment", {"items": items}).decode())
        found = answer.get("items")
        if not isinstance(found, list) or len(found) != len(items):
            raise ValueError("描画の補助プログラムの区切りの結果が依頼と合いません。")
        result = []
        for item, entry in zip(items, found):
            segments = entry.get("segments") if isinstance(entry, dict) else None
            if not isinstance(segments, list) or len(segments) != len(item["texts"]):
                raise ValueError("描画の補助プログラムの区切りの結果が依頼と合いません。")
            result.append(segments)
        return result

    def scan(self, items, rules):
        """[{width, height, lines, findings: [{kind, box}]}] for [{path, languages}]: where the text read in each picture
        matches `rules`. Only the kind and the box come back; the text that was read never leaves the helper."""
        answer = json.loads(self._call("scan", {"items": items, "rules": rules}).decode())
        found = answer.get("items")
        if not isinstance(found, list) or len(found) != len(items):
            raise ValueError("描画の補助プログラムの読み取りの結果が依頼と合いません。")
        kinds = set(rules["patterns"]) | ({"phone"} if rules.get("phone") else set())
        for entry in found:
            findings = entry.get("findings") if isinstance(entry, dict) else None
            if not isinstance(findings, list) or set(entry) != {"width", "height", "lines", "findings"}:
                raise ValueError("描画の補助プログラムの読み取りの結果の形が不正です。")
            for item in findings:
                box = item.get("box") if isinstance(item, dict) else None
                if (not isinstance(item, dict) or set(item) != {"kind", "box"} or item["kind"] not in kinds or not isinstance(box, list) or len(box) != 4
                        or not all(type(n) is int and n >= 0 for n in box)):
                    raise ValueError("描画の補助プログラムの読み取りの結果の形が不正です。")
        return found

    def pixels(self, items):
        """[[RGBA bytes of each rect]] for [{path, rects: [[x, y, width, height]]}]: each picture's pixels as it is drawn,
        four bytes a pixel with the alpha premultiplied, top row first. Only reads; nothing is decided by the helper."""
        data = self._call("pixels", {"items": items})
        sizes = [[rect[2] * rect[3] * 4 for rect in item["rects"]] for item in items]
        if len(data) != sum(sum(found) for found in sizes):
            raise ValueError("描画の補助プログラムが返した画素の量が依頼と合いません。")
        result, offset = [], 0
        for found in sizes:
            parts = []
            for size in found:
                parts.append(data[offset:offset + size])
                offset += size
            result.append(parts)
        return result

    def render(self, scene):
        """The raw RGB rows (top first) of a scene of scene['width'] x scene['height']."""
        data = self._call("render", scene)
        if len(data) != scene["width"] * scene["height"] * 3:
            raise ValueError("描画の補助プログラムの出力の大きさが依頼と合いません。")
        return data


def _environment():
    """A small, fixed environment: the helper needs no setting of the person's shell."""
    return {"PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8", "HOME": os.environ.get("HOME", "/")}


def _feed(path, mode, request):
    payload = json.dumps(request, ensure_ascii=False, sort_keys=True).encode()
    with subprocess.Popen([str(path), mode], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=_environment(), start_new_session=True) as process:
        try:
            stdout, stderr = process.communicate(payload, timeout=CALL_TIMEOUT)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise
        return subprocess.CompletedProcess([str(path), mode], process.returncode, stdout, stderr)
