"""保存先の移行。改名前（StoreGate）の保存先を、新しい保存先（LaunchTower）へ引き継ぐ。

順序は、コピー、比較、切替。旧保存先には書き込まず、台帳も旧保存先では開かない（別の場所に写してから開く）。
新しい保存先は、比較が全部通ってから1回の rename で現れる。途中で止まったときは作りかけを片付けるだけで、
旧保存先も新しい保存先も触らないまま残る。旧保存先を消す操作はここには無い。消すかどうかは利用者が決める。

台帳（案件の登録・版・確認記録）には、旧保存先の絶対パス（原稿のフォルダ、登録用の設定ファイル、ログ）が文字列で
入っている。コピーした台帳の中のそのパスだけを新しい保存先に書き換え、ほかの値は1つも変えない。確認記録の指紋は
原稿の内容から作るのでパスに左右されず、移行しても「再確認が必要」にはならない。"""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import workspace_location as location

SIDECARS = tuple(location.LEDGER + suffix for suffix in ("-wal", "-shm", "-journal"))
CHUNK = 1 << 20
MARGIN = 64 << 20


class MigrationStopped(ValueError):
    """止めた理由。そのまま利用者に見せる。"""


# ----- 中身の一覧 -----

def entries(folder):
    """(相対パス, 種類) の並び。種類は dir・file・link・other。台帳の補助ファイルは台帳と一緒に扱うので入れない。"""
    folder = Path(folder)
    found = []
    for root, dirs, files in os.walk(folder):
        base = Path(root)
        for name in list(dirs):
            path = base / name
            relative = path.relative_to(folder).as_posix()
            if path.is_symlink():
                dirs.remove(name)
                found.append((relative, "link"))
            else:
                found.append((relative, "dir"))
        for name in files:
            path = base / name
            if base == folder and name in SIDECARS:
                continue
            kind = "link" if path.is_symlink() else "file" if stat.S_ISREG(path.lstat().st_mode) else "other"
            found.append((path.relative_to(folder).as_posix(), kind))
    return sorted(found)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def measure(folder, listed):
    files = sum(1 for _, kind in listed if kind == "file")
    size = sum((Path(folder) / name).stat().st_size for name, kind in listed if kind == "file")
    for suffix in ("-wal", "-shm"):
        part = Path(folder) / (location.LEDGER + suffix)
        if part.is_file():
            size += part.stat().st_size
    return files, size


# ----- 書き換える絶対パス -----

def json_text(text):
    return json.dumps(text)[1:-1]


def spellings(path):
    """同じパスが台帳に残り得る書き方。そのまま、JSON の文字列としての書き方、スラッシュを逃がした書き方、URL の百分率表記。"""
    text = str(path).rstrip("/")
    return [text, json_text(text), text.replace("/", "\\/"), quote(text, safe="/"), quote(text, safe="")]


def path_pairs(source, dest):
    """(旧パスの書き方, 新パスの書き方) の並び。解決前と解決後の両方を、同じ書き方どうしで対にする。"""
    resolved_dest = Path(dest).parent.resolve() / Path(dest).name
    pairs = []
    for old, new in ((Path(source), Path(dest)), (Path(source).resolve(), resolved_dest)):
        for pair in zip(spellings(old), spellings(new)):
            if pair[0] != pair[1] and pair not in pairs:
                pairs.append(pair)
    return pairs


def boundary(forms):
    olds = sorted(set(forms), key=len, reverse=True)
    # 前後が名前の一部（別の階層の末尾、StoreGate Prototype、StoreGate-old など）なら、保存先のパスではない。
    return re.compile(r"(?<![A-Za-z0-9_.\-])(" + "|".join(re.escape(old) for old in olds)
                      + r")(?![A-Za-z0-9_.\-])(?! Prototype)(?!%20Prototype)")


def writing_variants(source):
    """旧パスが台帳に残り得る書き方。書き換え後にこれが1つでも残れば、書き換えきれていない。"""
    return list(dict.fromkeys(form for old in (Path(source), Path(source).resolve()) for form in spellings(old)))


def rewrite_value(value, apply):
    if isinstance(value, str):
        return apply(value)
    if isinstance(value, list):
        return [rewrite_value(item, apply) for item in value]
    if isinstance(value, dict):
        keys = [rewrite_value(key, apply) for key in value]
        if len(set(keys)) != len(keys):
            raise MigrationStopped("台帳の記録の鍵がパスの書き換えで重なるため、移行を止めました。")
        return dict(zip(keys, (rewrite_value(item, apply) for item in value.values())))
    return value


class Rewriter:
    def __init__(self, source, dest):
        self.pairs = path_pairs(source, dest)
        self.mapping = dict(self.pairs)
        self.pattern = boundary(self.mapping)
        self.leftover = boundary(writing_variants(source))

    def text(self, value):
        return self.pattern.sub(lambda match: self.mapping[match.group(1)], value)

    def cell(self, value):
        """セルの値の書き換え後。パスを含まない値、文字列でない値はそのまま返す。"""
        if not isinstance(value, str) or not self.pattern.search(value):
            return value
        changed = self.text(value)
        try:
            before = json.loads(value)
        except ValueError:
            return changed
        # JSON として読めていた値は、書き換え後も、パスの文字列だけが変わった同じ構造で読めること。
        try:
            after = json.loads(changed)
        except ValueError:
            raise MigrationStopped("台帳の記録をパスの書き換え後に読めなくなるため、移行を止めました。") from None
        if after != rewrite_value(before, self.text):
            raise MigrationStopped("台帳の記録がパスの書き換えで想定外に変わるため、移行を止めました。")
        return changed


# ----- 台帳 -----

def ledger_tables(db):
    return [name for (name,) in db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def snapshot_ledger(source, scratch):
    """旧保存先の台帳を scratch に写し、WAL を本体に畳んだコピーのパスを返す。旧保存先の台帳は開かない。"""
    original = Path(source) / location.LEDGER
    if not original.is_file():
        return None
    scratch = Path(scratch)
    scratch.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        part = Path(str(original) + suffix)
        if part.is_file():
            shutil.copy2(part, scratch / part.name)
    copy = scratch / location.LEDGER
    try:
        with closing(sqlite3.connect(copy)) as db:
            fold_wal(db)
            checked = db.execute("PRAGMA integrity_check").fetchall()
    except sqlite3.Error:
        raise MigrationStopped("旧保存先の台帳を読めません。旧保存先はそのままにして、移行を止めました。") from None
    if checked != [("ok",)]:
        raise MigrationStopped("旧保存先の台帳に不整合があります。旧保存先はそのままにして、移行を止めました。")
    ensure_folded(copy)
    return copy


def fold_wal(db):
    """WAL の記録を本体へ畳む。畳みきれなければ止める（本体だけを写すと、WAL にしか無い記録を落とすため）。"""
    busy, log, done = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    if busy or log != done:
        raise MigrationStopped("台帳の書きかけの記録を本体へ畳めませんでした。使っているプログラムを終了して、もう一度実行してください。")


def ensure_folded(ledger):
    """台帳の写しに、まだ本体へ入っていない WAL の記録が残っていないこと。"""
    wal = Path(str(ledger) + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise MigrationStopped("台帳の書きかけの記録が本体に入りきっていないため、移行を止めました。")


def rewrite_ledger(copy, rewriter, *, apply):
    """台帳のコピーの中の旧保存先のパスを数え、apply なら書き換える。{"表.列": 書き換えたセル数} を返す。"""
    counts = {}
    with closing(sqlite3.connect(copy)) as db:
        for table in ledger_tables(db):
            columns = [row[1] for row in db.execute(f'PRAGMA table_info("{table}")')]
            for column in columns:
                cells = db.execute(f'SELECT rowid, "{column}" FROM "{table}" WHERE typeof("{column}") = \'text\'').fetchall()
                for rowid, text in cells:
                    changed = rewriter.cell(text)
                    if changed != text:
                        counts[f"{table}.{column}"] = counts.get(f"{table}.{column}", 0) + 1
                        if apply:
                            db.execute(f'UPDATE "{table}" SET "{column}" = ? WHERE rowid = ?', (changed, rowid))
        if apply:
            db.commit()
            left = set()
            for table in ledger_tables(db):
                for column in [row[1] for row in db.execute(f'PRAGMA table_info("{table}")')]:
                    for (text,) in db.execute(f'SELECT "{column}" FROM "{table}" WHERE typeof("{column}") = \'text\''):
                        if rewriter.leftover.search(text):
                            left.add(f"{table}.{column}")
            if left:
                raise MigrationStopped("旧保存先のパスを書き換えきれない記録が台帳に残るため、移行を止めました。対象："
                                       + "、".join(sorted(left)))
            fold_wal(db)
    return counts


def read_ledger(path):
    """台帳の中身（定義と全行）。比較に使う。immutable で開くので、横に WAL や共有メモリのファイルを作らない。"""
    with closing(sqlite3.connect(f"file:{quote(str(path))}?mode=ro&immutable=1", uri=True)) as db:
        schema = db.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name").fetchall()
        rows = {table: db.execute(f'SELECT rowid, * FROM "{table}" ORDER BY rowid').fetchall()
                for table in ledger_tables(db)}
        checked = db.execute("PRAGMA integrity_check").fetchall()
    return schema, rows, checked


# ----- 使用中の確認 -----

def holders(paths):
    """指したファイルを開いているプロセスの番号。確認できなければ None。"""
    existing = [str(path) for path in paths if Path(path).exists()]
    if not existing:
        return []
    try:
        found = subprocess.run(["lsof", "-t", "--", *existing], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return sorted({int(item) for item in found.stdout.split() if item.isdigit()} - {os.getpid()})


# ----- 本体 -----

def preconditions(source, dest, listed, size, holders_of):
    """(止める理由の一覧, 使用中のプロセス)。"""
    problems = []
    source, dest = Path(source), Path(dest)
    if source.is_symlink():
        problems.append("旧保存先がシンボリックリンクです。実体の場所を指定してください。")
    target = dest.parent.resolve() / dest.name
    if source.resolve() == target or source.resolve() in target.parents or target in source.resolve().parents:
        problems.append("移行元と移行先が同じ場所か、一方がもう一方の中にあります。")
    if location.has_data(dest):
        problems.append("新しい保存先に別の記録があります。上書きしないため止めました。")
    elif dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        problems.append("新しい保存先の場所に、記録ではない別のものがあります。上書きしないため止めました。")
    if any(kind == "other" for _, kind in listed):
        problems.append("旧保存先に通常のファイルでもリンクでもないものがあります。")
    parent = dest.parent
    if parent.is_dir() and shutil.disk_usage(parent).free < size * 2 + MARGIN:
        problems.append("空き容量が足りません。旧保存先の2倍と余裕分の空きを確保してください。")
    using = holders_of([source / name for name in (location.LEDGER, *SIDECARS)])
    if using:
        problems.append("Launch Tower が旧保存先の台帳を使っています。終了してから、もう一度実行してください。")
    return problems, using


def copy_tree(source, target, listed):
    source, target = Path(source), Path(target)
    for relative, kind in listed:
        path, copy = source / relative, target / relative
        if kind == "dir":
            copy.mkdir(parents=True, exist_ok=True)
        elif kind == "link":
            copy.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(os.readlink(path), copy)
        elif kind == "file" and relative != location.LEDGER:
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, copy)
    for relative, kind in reversed(listed):
        if kind == "dir":
            shutil.copystat(source / relative, target / relative)


def compare_tree(source, target, listed):
    """コピーが元と同じかを調べ、違いの一覧を返す。台帳の本体はパスの書き換えで変わるので、中身は別に論理比較する。"""
    source, target = Path(source), Path(target)
    problems = []
    expected = {name: kind for name, kind in listed}
    actual = {name: kind for name, kind in entries(target)}
    for name in sorted(set(expected) | set(actual)):
        if expected.get(name) != actual.get(name):
            problems.append(f"{name}：" + ("コピーにありません" if name not in actual else "元にありません" if name not in expected else "種類が違います"))
    for name, kind in listed:
        if name not in actual or name == location.LEDGER:
            continue
        before, after = source / name, target / name
        if kind == "link":
            if os.readlink(before) != os.readlink(after):
                problems.append(f"{name}：リンク先が違います")
        elif kind == "file":
            if before.stat().st_size != after.stat().st_size or sha256(before) != sha256(after):
                problems.append(f"{name}：中身が違います")
            elif stat.S_IMODE(before.stat().st_mode) != stat.S_IMODE(after.stat().st_mode):
                problems.append(f"{name}：権限が違います")
            elif abs(before.stat().st_mtime - after.stat().st_mtime) > 1:
                problems.append(f"{name}：更新日時が違います")
    return problems


def compare_ledger(source_copy, target_ledger, rewriter):
    """旧台帳に書き換えだけを当てた結果が、新しい台帳と全行同じかを調べる。"""
    problems = []
    old_schema, old_rows, old_check = read_ledger(source_copy)
    new_schema, new_rows, new_check = read_ledger(target_ledger)
    if new_check != [("ok",)]:
        problems.append("新しい台帳の整合性検査が通りません")
    if old_schema != new_schema:
        problems.append("台帳の定義が違います")
    if sorted(old_rows) != sorted(new_rows):
        problems.append("台帳の表の一覧が違います")
    for table, rows in old_rows.items():
        expected = [tuple(rewriter.cell(value) for value in row) for row in rows]
        if [tuple(row) for row in new_rows.get(table, [])] != expected:
            problems.append(f"台帳の「{table}」の中身が違います")
    return problems, {table: len(rows) for table, rows in new_rows.items()}


def migrate_sample(source, dest, apply):
    """訓練モードの進み具合（小さな JSON）。移行先に同じものがあれば何もしない。"""
    source, dest = Path(source), Path(dest)
    if not location.has_data(source, location.SAMPLE_FILES):
        return {"state": "nothing_to_migrate"}
    if location.has_data(dest, location.SAMPLE_FILES):
        return {"state": "already_present"}
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        return {"state": "blocked", "reason": "移行先に別のものがあります。"}
    names = [name for name in location.SAMPLE_FILES if (source / name).is_file()]
    if not apply:
        return {"state": "ready", "files": len(names)}
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix=f".{dest.name}.migrating-", dir=dest.parent))
    try:
        for name in names:
            shutil.copy2(source / name, temp / name)
            if sha256(source / name) != sha256(temp / name):
                raise MigrationStopped("訓練モードの記録のコピーが元と一致しません。")
        if dest.is_dir():
            dest.rmdir()
        os.rename(temp, dest)
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    return {"state": "applied", "files": len(names)}


def migrate(source, dest, *, apply=False, skip_sample=False, holders_of=holders, now=None):
    source, dest = Path(source), Path(dest)
    if not source.is_dir():
        return {"state": "nothing_to_migrate", "from": str(source), "to": str(dest), "applied": False,
                "message": "旧保存先が見つかりません。移行するものはありません。"}
    if (dest / location.MIGRATION_MARKER).is_file():
        return {"state": "already_migrated", "from": str(source), "to": str(dest), "applied": False,
                "message": "すでに移行済みです。旧保存先は触っていません。"}
    listed = entries(source)
    files, size = measure(source, listed)
    problems, using = preconditions(source, dest, listed, size, holders_of)
    report = {"from": str(source), "to": str(dest), "applied": False, "files": files, "bytes": size,
              "in_use": "unknown" if using is None else using, "old_kept": True}
    if using is None:
        report["notice"] = "使用中かどうかを確認できませんでした（lsof がありません）。比較が通らなければ切り替えません。"
    if problems:
        if apply:
            raise MigrationStopped(" ".join(problems))
        return {**report, "state": "blocked", "problems": problems}
    rewriter = Rewriter(source, dest)
    with tempfile.TemporaryDirectory(prefix="launchtower-migrate-") as scratch:
        scratch = Path(scratch)
        if apply:
            return apply_migration(source, dest, listed, files, size, rewriter, report, scratch,
                                   skip_sample=skip_sample, now=now)
        # 書き込まない予行。台帳は写しの上で、書き換えるセルを数えるだけ。
        plan = snapshot_ledger(source, scratch / "plan")
        if plan:
            report["rewrite"] = rewrite_ledger(plan, rewriter, apply=False)
        if not skip_sample:
            report["sample"] = migrate_sample(*sample_paths(source, dest), apply=False)
        return {**report, "state": "ready"}


def sample_paths(source, dest):
    return Path(source).parent / location.LEGACY_SAMPLE_NAME, Path(dest).parent / location.SAMPLE_NAME


def apply_migration(source, dest, listed, files, size, rewriter, report, scratch, *, skip_sample, now):
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix=f".{dest.name}.migrating-", dir=dest.parent))
    try:
        # 1 コピー。台帳は旧保存先を開かずに写したものを書き換えて置く。
        copy_tree(source, temp, listed)
        ledger = snapshot_ledger(source, scratch / "copy")
        if ledger:
            report["rewrite"] = rewrite_ledger(ledger, rewriter, apply=True)
            ensure_folded(ledger)
            shutil.copy2(ledger, temp / location.LEDGER)
        # 2 比較。ファイルは中身まで、台帳は定義と全行を、旧台帳に書き換えだけを当てた結果と突き合わせる。
        problems = compare_tree(source, temp, listed)
        if ledger:
            fresh = snapshot_ledger(source, scratch / "verify")
            found, tables = compare_ledger(fresh, temp / location.LEDGER, rewriter)
            problems += found
            report["ledger_rows"] = tables
            for name in SIDECARS:
                leftover = temp / name
                if leftover.exists() and leftover.stat().st_size == 0:
                    leftover.unlink()
            if any((temp / name).exists() for name in SIDECARS):
                problems.append("新しい台帳に補助ファイルが残っています")
        if problems:
            raise MigrationStopped("コピーが元と一致しないため、切り替えずに止めました。" + "、".join(problems[:5])
                                   + (f" ほか{len(problems) - 5}件" if len(problems) > 5 else ""))
        # 3 切替。移行の印を置き、1回の rename で新しい保存先を出す。
        moment = (now or datetime.now(timezone.utc)).isoformat()
        (temp / location.MIGRATION_MARKER).write_text(json.dumps({
            "from": str(source), "to": str(dest), "at": moment, "files": files, "bytes": size,
            "rewritten_cells": report.get("rewrite", {}), "ledger_rows": report.get("ledger_rows", {}),
        }, ensure_ascii=False, indent=2) + "\n")
        if dest.is_dir() and not any(dest.iterdir()):
            dest.rmdir()
        os.rename(temp, dest)
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    report.update(state="applied", applied=True, compared=True)
    if not skip_sample:
        report["sample"] = migrate_sample(*sample_paths(source, dest), apply=True)
    report["next"] = ["新しい保存先で Launch Tower を開き、案件の一覧と確認記録が前と同じことを確かめてください。",
                      "旧保存先はそのまま残しています。消すのは、確認したうえで、利用者が決めてからにしてください。"]
    return report


def run(args, *, holders_of=holders):
    source = Path(args.source) if args.source else location.legacy_workspace()
    dest = Path(args.dest) if args.dest else location.default_workspace()
    return {"migration": migrate(source, dest, apply=args.apply, skip_sample=args.skip_sample, holders_of=holders_of)}
