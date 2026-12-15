"""Check App Preview video files against what Apple's page states, before anything is uploaded.

The values are the ones read from Apple's page (data/store-app-preview-specs.json). Only what a file's header states is
checked: extension, file size, length, pixel size and the video codec, and for each sound track its codec, channel
layout and sample rate. A file with no sound track, and a track that is not enabled, are warnings: the page lists
stereo audio and asks for every track to be enabled, but does not say a preview without audio is refused. What the video shows (a device frame, the whole
screen) is not looked at and stays a manual check. Nothing is saved and nothing is sent."""
import json
from datetime import datetime, timezone
from pathlib import Path

from video_probe import ProbeError, probe

DATA = Path(__file__).resolve().parent.parent / "data" / "store-app-preview-specs.json"
STALE_DAYS = 180
KINDS = ("iphone", "ipad", "mac", "tv", "vision")
UNREADABLE = "App Previewの仕様の資料を読み込めません。仕様は未確認です。公式ページで確認してください。"
MANUAL = ["動画がアプリを端末の枠で囲まず、画面全体で見せているかは、この検査では見ていません。目で確認してください。",
          "ビットレート（映像・音声）、フレームレート、H.264のプロファイルとレベル、PCMのビット深度、ポスターフレームは、"
          "この検査の対象外です。"]
NO_AUDIO = ("音声トラックがありません。Appleのページは音声をステレオと定めていますが、音声の無い動画を受け付けるかは"
            "書いていません。無音でもよいので、ステレオの音声を入れて書き出すと確実です。")


def read_day(entry, today):
    if not isinstance(entry, dict) or entry.get("status") != "verified":
        raise ValueError()
    seen = datetime.strptime(entry["verified_on"], "%Y-%m-%d").date()
    if seen > today:
        raise ValueError()
    return (today - seen).days > STALE_DAYS


def whole(value):
    if type(value) is not int or value <= 0:
        raise ValueError()
    return value


def specs(today=None, path=DATA):
    """The verified facts, or None when the data cannot be read. An entry that is not verified is left out."""
    today = today or datetime.now(timezone.utc).date()
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        limits = raw["limits"]
        stale = read_day(limits, today)
        result = {"extensions": [str(item).lower() for item in limits["extensions"]],
                  "max_bytes": whole(limits["max_megabytes"]) * 1_000_000, "max_megabytes": limits["max_megabytes"],
                  "min_seconds": whole(limits["min_seconds"]), "max_seconds": whole(limits["max_seconds"]),
                  "max_count": whole(limits["max_per_size_and_language"]),
                  "source_url": limits["source_url"], "verified_on": limits["verified_on"],
                  "codecs": {}, "resolutions": []}
        if not result["extensions"] or result["min_seconds"] > result["max_seconds"]:
            raise ValueError()
    except (OSError, ValueError, KeyError, TypeError):
        return None
    for entry in raw.get("codecs") if isinstance(raw.get("codecs"), list) else []:
        try:
            stale |= read_day(entry, today)
            code = entry["fourcc"]
            if not isinstance(code, str) or len(code) != 4:
                raise ValueError()
            result["codecs"][code] = {"title": entry["title"], "extensions": [str(item).lower() for item in entry["extensions"]]}
        except (ValueError, KeyError, TypeError):
            continue
    result["audio"] = {}
    for entry in raw.get("audio") if isinstance(raw.get("audio"), list) else []:
        try:
            stale |= read_day(entry, today)
            code, codecs = entry["video_fourcc"], [str(item) for item in entry["codecs"]]
            rates = [whole(item) for item in entry["sample_rates"]]
            layouts = [sorted(whole(item) for item in layout) for layout in entry["channel_layouts"]]
            if not isinstance(code, str) or len(code) != 4 or not codecs or not rates or not all(layouts):
                raise ValueError()
            result["audio"][code] = {"title": entry["title"], "codecs": codecs, "sample_rates": rates, "layouts": layouts}
        except (ValueError, KeyError, TypeError):
            continue
    for entry in raw.get("resolutions") if isinstance(raw.get("resolutions"), list) else []:
        try:
            stale |= read_day(entry, today)
            sizes = [(whole(width), whole(height)) for width, height in entry["sizes"]]
            if not sizes or entry["kind"] not in KINDS:
                raise ValueError()
            result["resolutions"].append({"id": entry["id"], "kind": entry["kind"], "title": entry["title"], "sizes": sizes})
        except (ValueError, KeyError, TypeError):
            continue
    result["stale"] = stale
    return result


def row(name, state, message, **extra):
    return {"name": name, "state": state, "message": message, **extra}


def seconds_text(value):
    return f"{value:.2f}".rstrip("0").rstrip(".")


def check_file(path, kind=None, spec=None, size=None):
    """One file's result. state is "accepted" when every check passed, "rejected" when a stated limit is broken,
    "unreadable" when the header could not be read, and "unverified" when a fact needed for a check is missing."""
    path = Path(path)
    spec = specs() if spec is None else spec
    result = {"file": path.name}
    if not spec:
        return {**result, "state": "unverified", "checks": [row("specs", "unverified", UNREADABLE)]}
    checks = []
    extension = path.suffix.lower()
    listed = "、".join(spec["extensions"])
    checks.append(row("extension", "accepted", f"拡張子 {extension} は受け付けられます。") if extension in spec["extensions"]
                  else row("extension", "rejected", f"拡張子 {extension or '（なし）'} は受け付けられません。{listed} のいずれかにしてください。"))
    try:
        size = path.stat().st_size if size is None else size
    except OSError:
        return {**result, "state": "unreadable",
                "checks": checks + [row("container", "unreadable", "ファイルを読み取れません。")]}
    megabytes = f"{size / 1_000_000:.1f}MB"
    checks.append(row("size", "accepted", f"容量 {megabytes} は上限 {spec['max_megabytes']}MB 以内です。", bytes=size)
                  if size <= spec["max_bytes"] else
                  row("size", "rejected", f"容量 {megabytes} が上限 {spec['max_megabytes']}MB を超えています。", bytes=size))
    try:
        if not size:
            raise ProbeError("empty file")
        video = probe(path)
    except ProbeError as error:
        checks.append(row("container", "unreadable",
                          "MP4 / QuickTime のヘッダーを読み取れません。長さ・寸法・コーデックは未確認です。"
                          "動画として書き出し直してください。", reason=str(error)))
        return {**result, "state": "unreadable", "checks": checks}
    length = seconds_text(video["seconds"])
    low, high = spec["min_seconds"], spec["max_seconds"]
    checks.append(row("duration", "accepted", f"長さ {length} 秒は {low}〜{high} 秒の範囲内です。", seconds=video["seconds"])
                  if low <= video["seconds"] <= high else
                  row("duration", "rejected", f"長さ {length} 秒は {low}〜{high} 秒の範囲外です。", seconds=video["seconds"]))
    width, height = video["width"], video["height"]
    matches = [item for item in spec["resolutions"]
               if (kind is None or item["kind"] == kind) and (width, height) in item["sizes"]]
    turn = "上下を逆にする" if video["rotation"] == 180 else "縦横を入れ替える"
    turned = (f"（ファイル内は {video['coded_width']}×{video['coded_height']} で、{turn}回転指定つき。"
              "回転指定をAppleがどう扱うかは未確認です）" if video["rotation"] else "")
    extra = {"width": width, "height": height, "rotation": video["rotation"]}
    if matches:
        names = "」「".join(item["title"] for item in matches[:3]) + ("」ほか" if len(matches) > 3 else "」")
        checks.append(row("resolution", "accepted", f"解像度 {width}×{height} は「{names}の動画として扱えます。{turned}",
                          classes=[item["id"] for item in matches], **extra))
    elif not spec["resolutions"]:
        checks.append(row("resolution", "unverified", f"解像度 {width}×{height} は未確認です。{UNREADABLE}", **extra))
    else:
        others = [item for item in spec["resolutions"] if (width, height) in item["sizes"]] if kind else []
        reason = (f"この解像度は「{others[0]['title']}」のもので、指定した種類（{kind}）のものではありません。"
                  if others else "Appleの公式ページの「Accepted resolutions」にこの解像度はありません。")
        checks.append(row("resolution", "rejected",
                          f"解像度 {width}×{height} は、Appleのどの画面サイズの動画としても扱えません。{reason}{turned}", **extra))
    codec = spec["codecs"].get(video["codec"])
    if not spec["codecs"]:
        checks.append(row("codec", "unverified", f"映像コーデック {video['codec']} は未確認です。{UNREADABLE}", fourcc=video["codec"]))
    elif not codec:
        accepted = "、".join(item["title"] for item in spec["codecs"].values())
        checks.append(row("codec", "rejected", f"映像コーデック {video['codec']} は受け付けられません。{accepted} のいずれかにしてください。",
                          fourcc=video["codec"]))
    elif extension in spec["extensions"] and extension not in codec["extensions"]:
        checks.append(row("codec", "rejected", f"{codec['title']} は {'、'.join(codec['extensions'])} のファイルだけ受け付けられます"
                                               f"（このファイルは {extension}）。", fourcc=video["codec"]))
    else:
        checks.append(row("codec", "accepted", f"映像コーデックは {codec['title']} です。", fourcc=video["codec"]))
    checks += audio_checks(video, spec.get("audio", {}))
    # A warning row is shown but does not change the file's state.
    states = {item["state"] for item in checks}
    state = "rejected" if "rejected" in states else "unverified" if "unverified" in states else "accepted"
    return {**result, "state": state, "checks": checks}


def audio_checks(video, rules):
    """The rows for the sound tracks: their codec, sample rate and stereo layout against the page's audio entry for the
    video's codec, and a warning for no sound track or a track that is not enabled."""
    rows = []
    sounds = video.get("audio", [])
    if video.get("disabled_tracks"):
        rows.append(row("tracks", "warning", f"有効になっていないトラックが {video['disabled_tracks']} 本あります。"
                                             "Appleのページは、すべてのトラックを有効にするよう求めています。",
                        disabled=video["disabled_tracks"]))
    if not sounds:
        return rows + [row("audio", "warning", NO_AUDIO, tracks=0)]
    rule = rules.get(video["codec"])
    if not rule:
        return rows + [row("audio", "unverified", f"映像コーデック {video['codec']} の動画の音声の仕様は未確認です。"
                                                  "公式ページで確認してください。", tracks=len(sounds))]
    codecs = [item["codec"] for item in sounds]
    unknown = [code or "（読めません）" for code in codecs if code not in rule["codecs"]]
    listed = "、".join(rule["codecs"])
    if not unknown:
        rows.append(row("audio_codec", "accepted", f"音声コーデック {'、'.join(codecs)} は受け付けられます。", codecs=codecs))
    elif video["codec"] == "avc1" and all(codecs):
        # The page gives H.264 previews one audio codec, AAC, so any other code is not it.
        rows.append(row("audio_codec", "rejected", f"音声コーデック {'、'.join(unknown)} は受け付けられません。"
                                                   f"{rule['title']} の音声は AAC（{listed}）にしてください。", codecs=codecs))
    else:
        rows.append(row("audio_codec", "unverified", f"音声コーデック {'、'.join(unknown)} が {rule['title']} で使えるかは"
                                                     f"未確認です（確認済みは {listed}）。", codecs=codecs))
    rates = [item["sample_rate"] for item in sounds]
    allowed = "・".join(f"{rate / 1000:g}kHz" for rate in rule["sample_rates"])
    if None in rates:
        rows.append(row("audio_rate", "unverified", "音声のサンプルレートを読み取れません。", sample_rates=rates))
    elif all(rate in rule["sample_rates"] for rate in rates):
        rows.append(row("audio_rate", "accepted", f"音声のサンプルレートは {allowed} のいずれかです。", sample_rates=rates))
    else:
        shown = "、".join(f"{rate / 1000:g}kHz" for rate in rates)
        rows.append(row("audio_rate", "rejected", f"音声のサンプルレート {shown} は受け付けられません。{allowed} にしてください。",
                        sample_rates=rates))
    channels = [item["channels"] for item in sounds]
    if None in channels:
        rows.append(row("audio_layout", "unverified", "音声のチャンネル数を読み取れません。", channels=channels))
    elif sorted(channels) in rule["layouts"]:
        rows.append(row("audio_layout", "accepted", "音声はAppleのページのステレオの組み方に合っています。", channels=channels))
    else:
        shown = "＋".join(f"{count}ch" for count in channels)
        rows.append(row("audio_layout", "rejected", f"音声トラックの組み方（{shown}）は、Appleのページのステレオの組み方"
                                                    "（2チャンネルのトラック1本、または1チャンネルのトラック2本）に合いません。",
                        channels=channels))
    return rows


def check(target, kind=None, spec=None):
    """The report for one file, or for every video file under a folder (by extension). A folder with no video file,
    or a path that is neither, is an error for the caller to show."""
    target = Path(target).expanduser()
    spec = specs() if spec is None else spec
    if target.is_dir():
        wanted = set(spec["extensions"]) if spec else {".mov", ".m4v", ".mp4"}
        # A name or folder starting with "." is skipped: macOS writes `._<name>` beside a file on a non-Mac disk (its
        # resource fork, not a video), and hidden folders are not part of what the person meant to check.
        files = sorted(path for path in target.rglob("*") if path.is_file() and path.suffix.lower() in wanted
                       and not any(part.startswith(".") for part in path.relative_to(target).parts))
        if not files:
            raise ValueError("このフォルダに動画ファイル（.mov、.m4v、.mp4）がありません。")
    elif target.is_file():
        files = [target]
    else:
        raise ValueError("動画ファイルかフォルダを指定してください。")
    results = [check_file(path, kind, spec or {}) for path in files]
    states = {item["state"] for item in results}
    overall = next(state for state in ("rejected", "unreadable", "unverified", "accepted") if state in states)
    notes = list(MANUAL)
    if spec:
        notes.insert(0, f"App Previewは、1つの画面サイズ・言語につき {spec['max_count']} 本までです。本数はこの検査では数えません。")
        if spec["stale"]:
            notes.append(f"仕様は {spec['verified_on']} に確認したものです。古いため公式ページで再確認してください。")
    return {"state": overall, "kind": kind, "files": results, "notes": notes,
            "source_url": spec["source_url"] if spec else "", "verified_on": spec["verified_on"] if spec else None}
