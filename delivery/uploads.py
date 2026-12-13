"""Pre-check of files that must be handed to a store screen, and the planned manual step when a browser tool cannot carry them.

Measured failure: Claude in Chrome `file_upload` refused a ~11.6 MB signed AAB for two independent reasons.
1. It only reads paths the session may read (attachments, working/outputs/uploads folders, folders the user connected).
2. The combined size of one call must stay under 10 MB.
Either one alone means the browser cannot carry the file. This module says so before the step is tried and turns the
fallback into a planned step for the person (reveal in Finder, drag and drop, read back), never a failure.
Nothing here reads file contents, touches the network, or copies a secret.
"""
import os
import shlex
import shutil
from pathlib import Path

# Source: the tool description of `file_upload` ("The combined size of all files in a single call must stay under 10 MB").
BROWSER_LIMIT_BYTES = 10 * 1024 * 1024
SECRET_SUFFIXES = {".jks", ".keystore", ".p8", ".p12", ".pem", ".pfx", ".key", ".mobileprovision", ".cer"}
SECRET_NAMES = {"signing.properties", "key.properties", "keystore.properties", "local.properties", "google-services.json",
                "service-account.json", ".env"}
SECRET_WORDS = ("keystore", "secret", "credential", "password", "private")
SHRINK_HINTS = ("R8によるコード縮小とリソース縮小を有効にする", "使っていない依存ライブラリと大きな同梱素材を見直す",
                "画像はWebPなどの圧縮形式にする")  # proposals only: the app owner decides


def secret_name(path):
    name = path.name.lower()
    return (path.suffix.lower() in SECRET_SUFFIXES or name in SECRET_NAMES or name.startswith(".env")
            or any(word in name for word in SECRET_WORDS))


def is_secret(path):
    """By the name given and, through any link, by the name of the file it reaches."""
    path = Path(path)
    if secret_name(path):
        return True
    try:
        return secret_name(path.resolve())
    except (OSError, RuntimeError):
        return True


def inside(path, roots):
    resolved = Path(path).resolve()
    return any(resolved == Path(root).resolve() or Path(root).resolve() in resolved.parents for root in roots)


def inspect(paths, readable_roots=None, limit=BROWSER_LIMIT_BYTES):
    """One row per file plus a verdict for handing them to the browser tool in a single call.
    readable_roots=None means the session's readable folders are unknown: the scope is reported as unknown, not as a pass."""
    rows, total = [], 0
    for raw in paths:
        path = Path(raw).expanduser()
        row = {"name": path.name, "path": str(path)}
        if is_secret(path):
            row.update(state="secret", size_bytes=None, message="鍵・認証情報にあたる名前です。アップロード対象にも、コピー対象にもしません。")
        elif not path.is_file():
            row.update(state="missing", size_bytes=None, message="ファイルが見つかりません。ビルドをやり直すか、パスを確認してください。")
        else:
            size = path.stat().st_size
            total += size
            reasons = []
            if size >= limit:
                reasons.append("too_large")
            if readable_roots is not None and not inside(path, readable_roots):
                reasons.append("outside_session_scope")
            row.update(size_bytes=size, size_mb=round(size / 1024 / 1024, 1), reasons=reasons,
                       scope="unknown" if readable_roots is None else ("inside" if "outside_session_scope" not in reasons else "outside"),
                       state="manual" if reasons else "browser_ok")
            row["message"] = describe(row)
        rows.append(row)
    over = total >= limit
    usable = [row for row in rows if row["state"] in ("browser_ok", "manual")]
    route = "manual_drag" if any(row["state"] == "manual" for row in rows) else "browser_upload"
    if any(row["state"] in ("secret", "missing") for row in rows):
        route = "blocked"
    return {"route": route, "total_bytes": total, "total_mb": round(total / 1024 / 1024, 1), "limit_mb": limit // 1024 // 1024,
            "files": rows, "one_file_per_call": over and route == "browser_upload" and len(usable) > 1}


def describe(row):
    parts = []
    if "too_large" in row["reasons"]:
        parts.append(f"{row['size_mb']} MBでブラウザ操作の上限（1回の合計10MB未満）を超えます")
    if "outside_session_scope" in row["reasons"]:
        parts.append("セッションが読める範囲の外にあります")
    if not parts:
        suffix = "。読める範囲は未確認です。拒否されたら手動手順に切り替えます" if row["scope"] == "unknown" else ""
        return f"{row['size_mb']} MB。ブラウザ操作で渡せます{suffix}"
    return "、".join(parts) + "。ブラウザ操作では渡せないため、予定された手動の1ステップに切り替えます。"


def manual_step(rows, destination):
    """The planned step for the person. `destination` names the exact screen field, e.g. the Play Console internal-test release."""
    files = [row for row in rows if row["state"] == "manual"]
    if not files:
        return None
    reveal = " && ".join(f"open -R {shlex.quote(row['path'])}" for row in files)
    return {
        "title": "ファイルを手でドラッグして渡す（予定された手動の1ステップ）",
        "owner": "person",
        "files": [{"name": row["name"], "size_mb": row["size_mb"]} for row in files],
        "reveal_command": reveal,
        "steps": [
            f"エージェントが {destination} の画面を開き、アップロード欄が見える状態にします。",
            "Finderでファイルを表示します（上の reveal_command、またはエージェントが開きます）。",
            "表示されたファイルをブラウザのアップロード欄へドラッグ＆ドロップします。",
            "アップロード完了の表示が出たら、エージェントに『できた』と伝えます。",
        ],
        "readback": "エージェントが画面を読み戻し、ファイル名と版・ビルド番号（Androidはversion code）が登録内容と一致することを確認して、"
                    "`record-readback` で記録します。読み戻すまでは完了にしません。",
        "stays_with_person": "ストアへの提出と公開の承認は、この手順と無関係に本人の承認が必要です。",
    }


def shrink_options(rows):
    """Offered only when an Android bundle is over the browser limit. Whether to do any of it is the app owner's call."""
    if any(row["state"] == "manual" and "too_large" in row.get("reasons", []) and row["name"].endswith(".aab") for row in rows):
        return {"decision": "app_owner", "message": "軽量化は任意です。10MB未満にしなくても、手動のドラッグ＆ドロップで提出できます。",
                "options": list(SHRINK_HINTS)}
    return None


def stage(paths, folder):
    """Copy non-secret files into a folder the session can read. This fixes the scope reason only, never the 10 MB one.

    Paths keep their place below the folder the files share, so two files of one name (phone/01.png, tablet-7/01.png)
    never land on each other. A link is never followed, and a copy is never written over a file already there."""
    folder = Path(folder)
    copied, refused, collided = [], [], []
    usable = []
    for raw in paths:
        path = Path(raw).expanduser()
        if path.is_symlink() or is_secret(path) or not path.is_file():
            refused.append(path.name)
        else:
            usable.append(path.absolute())
    base = Path(os.path.commonpath([str(path.parent) for path in usable])) if usable else None
    taken = set()
    for path in usable:
        target = folder / path.relative_to(base)
        if target in taken or target.exists() or target.is_symlink():
            collided.append(str(path.relative_to(base)))
            continue
        taken.add(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target, follow_symlinks=False)
        copied.append(str(target))
    return {"copied": copied, "refused": refused, **({"collided": collided} if collided else {})}


def plan(paths, destination, readable_roots=None, limit=BROWSER_LIMIT_BYTES):
    result = inspect(paths, readable_roots, limit)
    result["manual_step"] = manual_step(result["files"], destination)
    result["shrink"] = shrink_options(result["files"])
    result["summary"] = {
        "browser_upload": "ブラウザ操作でそのまま渡せます。",
        "manual_drag": "ブラウザ操作では渡せません。手動のドラッグ＆ドロップを予定の手順として案内します。",
        "blocked": "鍵・認証情報、または見つからないファイルが含まれます。内容を確認してください。",
    }[result["route"]]
    return result
