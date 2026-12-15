"""保存先の解決規則と、旧保存先（StoreGate）から新しい保存先（LaunchTower）への移行。

実データには触れない。すべて一時フォルダの中の疑似保存先で行い、台帳は本物のエンジンの作り方（launchtower.database）で作る。"""
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

import launchtower
import workspace_location as location
import workspace_migration as migration

DELIVERY = Path(__file__).resolve().parent


def tree_state(folder):
    """フォルダの全ファイルの (相対パス, 中身の sha256, 更新日時)。移行元が変わっていないことの確認に使う。"""
    folder = Path(folder)
    state = {}
    for path in sorted(folder.rglob("*")):
        if path.is_file() and not path.is_symlink():
            state[path.relative_to(folder).as_posix()] = (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
        else:
            state[path.relative_to(folder).as_posix()] = (os.readlink(path) if path.is_symlink() else "dir", 0)
    return state


def no_holders(paths):
    return []


class Workspace(unittest.TestCase):
    """~/Library/Application Support に当たる場所を一時フォルダに置いた疑似環境。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.support = self.home / "Library/Application Support"
        self.support.mkdir(parents=True)
        self.old = self.support / "StoreGate"
        self.new = self.support / "LaunchTower"

    def make_old(self, keep_connection=False):
        """旧保存先を、利用者の実際の中身に近い形で作る。台帳には旧保存先の絶対パスが入る。"""
        old = self.old
        (old / "starts/appA/listing").mkdir(parents=True)
        (old / "starts/appA/profile.json").write_text(json.dumps({"app": "appA"}))
        (old / "starts/appA/listing/name.txt").write_text("アプリA\n")
        (old / "release-config/appA").mkdir(parents=True)
        (old / "release-config/appA/register.json").write_text('{"id": "appA"}')
        (old / "logs/appA").mkdir(parents=True)
        (old / "logs/appA/build.log").write_text(f"read {old}/release-config/appA/register.json\n")
        (old / "updates/appA").mkdir(parents=True)
        (old / "list-order.json").write_text('["appA"]')
        (old / "onboarding-state.json").write_text('{"done": true}')
        (old / "empty-folder").mkdir()
        os.symlink("release-config", old / "config-link")
        os.chmod(old / "list-order.json", 0o600)
        resolved = old.resolve()
        with launchtower.database(old) as db, db:
            db.execute("INSERT INTO profiles VALUES (?, ?)", ("appA", json.dumps({
                "id": "appA", "repo": "/Users/example/Projects/appA",
                "release_config": f"{old}/release-config/appA/register.json",
                "other": f"{resolved}/release-config/appA/register.json"})))
            db.execute("INSERT INTO profiles VALUES (?, ?)", ("appB", json.dumps({"id": "appB", "repo": "/Users/example/appB"})))
            db.execute("INSERT INTO releases VALUES (?, ?)", ("appA-1", json.dumps({
                "id": "appA-1", "app": "appA", "metadata": f"{old}/starts/appA/listing",
                "note": f"{old.parent}/StoreGate Prototype/release-progress.json", "name": "アプリA"}, ensure_ascii=False)))
            db.execute("INSERT INTO releases VALUES (?, ?)", ("appB-1", json.dumps({"id": "appB-1", "app": "appB"})))
            db.execute("INSERT INTO operations VALUES (?, ?, ?, ?, ?, ?)",
                       ("appA-1", "build", "d1", "done", json.dumps({"log": f"{old}/logs/appA/build.log"}), "2026-12-01T00:00:00+00:00"))
        return old

    def ledger_rows(self, folder):
        with closing(sqlite3.connect(Path(folder) / "delivery.sqlite3")) as db:
            return {table: db.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall() for table in migration.ledger_tables(db)}


class Location(Workspace):
    def test_environment_override_wins_even_when_other_places_have_data(self):
        self.make_old()
        chosen = self.home / "elsewhere"
        self.assertEqual(location.resolve(str(chosen), self.home), chosen)

    def test_a_blank_override_is_ignored(self):
        self.assertEqual(location.resolve("  ", self.home), self.new)

    def test_nothing_anywhere_uses_the_new_place(self):
        self.assertEqual(location.resolve(None, self.home), self.new)

    def test_only_the_old_place_with_records_keeps_using_it(self):
        self.make_old()
        self.assertEqual(location.resolve(None, self.home), self.old)

    def test_an_old_place_without_any_record_does_not_count(self):
        self.old.mkdir()
        (self.old / "stray.txt").write_text("x")
        self.assertEqual(location.resolve(None, self.home), self.new)

    def test_the_new_place_wins_once_it_has_records(self):
        self.make_old()
        self.new.mkdir()
        (self.new / "delivery.sqlite3").write_bytes(b"")
        self.assertEqual(location.resolve(None, self.home), self.new)

    def test_an_empty_new_folder_does_not_hide_the_old_records(self):
        self.make_old()
        self.new.mkdir()
        self.assertEqual(location.resolve(None, self.home), self.old)

    def test_the_sample_place_follows_the_same_rule(self):
        self.assertEqual(location.resolve_sample(self.home), self.support / "LaunchTower Prototype")
        old = self.support / "StoreGate Prototype"
        old.mkdir()
        (old / "release-progress.json").write_text("{}")
        self.assertEqual(location.resolve_sample(self.home), old)
        new = self.support / "LaunchTower Prototype"
        new.mkdir()
        (new / "release-progress.json").write_text("{}")
        self.assertEqual(location.resolve_sample(self.home), new)

    def test_guard_context_uses_the_same_rule(self):
        spec = DELIVERY.parent / "scripts/guard-context.py"
        probe = ("import importlib.util, sys\n"
                 f"spec = importlib.util.spec_from_file_location('guard_context', {str(spec)!r})\n"
                 "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
                 "print(m.workspace())\n")

        def chosen(**env):
            base = {k: v for k, v in os.environ.items() if k not in ("LAUNCHTOWER_WORKSPACE_DIR", "STOREGATE_WORKSPACE_DIR")}
            out = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True,
                                 env={**base, "HOME": str(self.home), **env}, check=True)
            return Path(out.stdout.strip())

        self.assertEqual(chosen(), self.new)
        self.make_old()
        self.assertEqual(chosen(), self.old)
        self.assertEqual(chosen(LAUNCHTOWER_WORKSPACE_DIR=str(self.home / "x")), self.home / "x")
        self.assertEqual(chosen(STOREGATE_WORKSPACE_DIR=str(self.home / "y")), self.home / "y")
        (self.new).mkdir()
        (self.new / "delivery.sqlite3").write_bytes(b"")
        self.assertEqual(chosen(), self.new)


class Rewriting(unittest.TestCase):
    def test_every_way_the_old_path_is_written_is_rewritten(self):
        rewriter = migration.Rewriter("/Users/e/Library/Application Support/StoreGate",
                                      "/Users/e/Library/Application Support/LaunchTower")
        base = "/Users/e/Library/Application Support"
        self.assertEqual(rewriter.text(f"{base}/StoreGate/starts/a"), f"{base}/LaunchTower/starts/a")
        self.assertEqual(rewriter.text(f"file://{base.replace(' ', '%20')}/StoreGate/x"),
                         f"file://{base.replace(' ', '%20')}/LaunchTower/x")
        self.assertEqual(rewriter.text(f"{base}/StoreGate"), f"{base}/LaunchTower")

    def test_names_that_only_start_like_the_old_path_are_left_alone(self):
        rewriter = migration.Rewriter("/Users/e/Library/Application Support/StoreGate",
                                      "/Users/e/Library/Application Support/LaunchTower")
        base = "/Users/e/Library/Application Support"
        for text in (f"{base}/StoreGate Prototype/x", f"{base}/StoreGate-old/x", f"{base}/StoreGate2/x",
                     f"/mnt{base}/StoreGate/x", f"{base}/StoreGate.bak"):
            self.assertEqual(rewriter.text(text), text, text)

    def test_a_json_cell_must_stay_the_same_shape_after_the_rewrite(self):
        rewriter = migration.Rewriter("/a/StoreGate", "/a/LaunchTower")
        cell = json.dumps({"path": "/a/StoreGate/x", "list": ["/a/StoreGate", 3, None], "plain": "no path"})
        self.assertEqual(json.loads(rewriter.cell(cell)), {"path": "/a/LaunchTower/x", "list": ["/a/LaunchTower", 3, None], "plain": "no path"})
        self.assertEqual(rewriter.cell(7), 7)
        self.assertEqual(rewriter.cell("nothing to do"), "nothing to do")


class DryRun(Workspace):
    def test_a_dry_run_changes_nothing_and_reports_what_would_be_done(self):
        self.make_old()
        before = tree_state(self.old)
        report = migration.migrate(self.old, self.new, holders_of=no_holders)
        self.assertEqual(report["state"], "ready")
        self.assertFalse(report["applied"])
        self.assertFalse(self.new.exists())
        self.assertEqual(tree_state(self.old), before)
        self.assertGreater(report["files"], 5)
        self.assertEqual(report["in_use"], [])
        self.assertEqual(report["rewrite"], {"profiles.data": 1, "releases.data": 1, "operations.data": 1})

    def test_nothing_to_migrate_when_the_old_place_is_absent(self):
        report = migration.migrate(self.old, self.new, holders_of=no_holders)
        self.assertEqual(report["state"], "nothing_to_migrate")
        self.assertFalse(self.new.exists())

    def test_a_program_using_the_old_ledger_blocks_the_run(self):
        self.make_old()
        report = migration.migrate(self.old, self.new, holders_of=lambda paths: [4242])
        self.assertEqual(report["state"], "blocked")
        self.assertEqual(report["in_use"], [4242])
        with self.assertRaises(migration.MigrationStopped):
            migration.migrate(self.old, self.new, apply=True, holders_of=lambda paths: [4242])
        self.assertFalse(self.new.exists())

    def test_an_unknown_use_state_does_not_block_but_says_so(self):
        self.make_old()
        report = migration.migrate(self.old, self.new, holders_of=lambda paths: None)
        self.assertEqual(report["state"], "ready")
        self.assertEqual(report["in_use"], "unknown")
        self.assertIn("notice", report)

    def test_a_new_place_that_already_has_records_is_never_overwritten(self):
        self.make_old()
        self.new.mkdir()
        (self.new / "delivery.sqlite3").write_bytes(b"keep")
        report = migration.migrate(self.old, self.new, holders_of=no_holders)
        self.assertEqual(report["state"], "blocked")
        with self.assertRaises(migration.MigrationStopped):
            migration.migrate(self.old, self.new, apply=True, holders_of=no_holders)
        self.assertEqual((self.new / "delivery.sqlite3").read_bytes(), b"keep")

    def test_something_else_in_the_new_place_is_never_overwritten(self):
        self.make_old()
        self.new.mkdir()
        (self.new / "notes.txt").write_text("mine")
        with self.assertRaises(migration.MigrationStopped):
            migration.migrate(self.old, self.new, apply=True, holders_of=no_holders)
        self.assertEqual((self.new / "notes.txt").read_text(), "mine")

    def test_too_little_free_space_blocks_before_anything_is_copied(self):
        self.make_old()
        with patch("workspace_migration.shutil.disk_usage", return_value=SimpleNamespace(total=10, used=10, free=0)):
            with self.assertRaises(migration.MigrationStopped) as caught:
                migration.migrate(self.old, self.new, apply=True, holders_of=no_holders)
        self.assertIn("空き容量", str(caught.exception))
        self.assertFalse(self.new.exists())
        self.assertEqual(self.leftovers(), [])

    def test_a_symlinked_old_place_is_refused(self):
        self.make_old()
        link = self.support / "StoreGate-link"
        os.symlink(self.old, link)
        report = migration.migrate(link, self.new, holders_of=no_holders)
        self.assertEqual(report["state"], "blocked")

    def test_the_new_place_inside_the_old_one_is_refused(self):
        self.make_old()
        report = migration.migrate(self.old, self.old / "inner", holders_of=no_holders)
        self.assertEqual(report["state"], "blocked")

    def leftovers(self):
        return sorted(path.name for path in self.support.iterdir() if "migrating" in path.name)


class Apply(Workspace):
    def migrate(self, **kwargs):
        return migration.migrate(self.old, self.new, apply=True, holders_of=no_holders, **kwargs)

    def test_the_whole_place_is_copied_compared_and_switched(self):
        self.make_old()
        before = tree_state(self.old)
        report = self.migrate()
        self.assertEqual(report["state"], "applied")
        self.assertTrue(report["applied"] and report["compared"] and report["old_kept"])
        self.assertTrue((self.new / "starts/appA/listing/name.txt").is_file())
        self.assertEqual((self.new / "starts/appA/listing/name.txt").read_text(), "アプリA\n")
        self.assertTrue((self.new / "empty-folder").is_dir())
        self.assertEqual(os.readlink(self.new / "config-link"), "release-config")
        self.assertEqual(oct((self.new / "list-order.json").stat().st_mode & 0o777), "0o600")
        self.assertEqual(tree_state(self.old), before, "旧保存先は1バイトも変わらない")
        self.assertEqual([], [p.name for p in self.support.iterdir() if "migrating" in p.name])

    def test_the_marker_records_where_it_came_from_and_stops_a_second_run(self):
        self.make_old()
        self.migrate()
        marker = json.loads((self.new / location.MIGRATION_MARKER).read_text())
        self.assertEqual(marker["from"], str(self.old))
        self.assertEqual(marker["to"], str(self.new))
        self.assertGreater(marker["files"], 0)
        again = migration.migrate(self.old, self.new, apply=True, holders_of=no_holders)
        self.assertEqual(again["state"], "already_migrated")

    def test_ledger_paths_point_at_the_new_place_and_nothing_else_changes(self):
        self.make_old()
        before = self.ledger_rows(self.old)
        self.migrate()
        after = self.ledger_rows(self.new)
        self.assertEqual(sorted(before), sorted(after))
        old_text, new_text = str(self.old), str(self.new)
        for table, rows in before.items():
            self.assertEqual(len(rows), len(after[table]), table)
            for was, now in zip(rows, after[table]):
                expected = tuple(self.swap(value, old_text, new_text) for value in was)
                self.assertEqual(now, expected, table)
        blob = json.dumps(after, ensure_ascii=False)
        self.assertNotIn(old_text + "/", blob)
        self.assertNotIn(str(self.old.resolve()) + "/", blob)
        self.assertIn(new_text + "/starts/appA/listing", blob)
        # 別の保存先（StoreGate Prototype）と、保存先の外のパスは書き換えない。
        self.assertIn("StoreGate Prototype/release-progress.json", blob)
        self.assertIn("/Users/example/Projects/appA", blob)
        for table, rows in after.items():
            for row in rows:
                for value in row:
                    if isinstance(value, str) and value.startswith("{"):
                        json.loads(value)

    @staticmethod
    def swap(value, old, new):
        if not isinstance(value, str):
            return value
        # 解決前の書き方は解決前のまま、解決後の書き方は解決後のまま、新しい保存先へ移る。
        resolved_old, resolved_new = str(Path(old).resolve()), str(Path(new).parent.resolve() / Path(new).name)
        for was, now in sorted({(old, new), (resolved_old, resolved_new)}, key=lambda pair: -len(pair[0])):
            value = value.replace(was + "/", now + "/").replace(was + '"', now + '"')
        return value

    def test_the_new_ledger_is_sound_and_has_no_side_files(self):
        self.make_old()
        self.migrate()
        # 側のファイルの有無は、この試験が台帳を開く前に確かめる（Apple の SQLite は閉じても残すことがある）。
        names = {path.name for path in self.new.iterdir()}
        self.assertNotIn("delivery.sqlite3-wal", names)
        self.assertNotIn("delivery.sqlite3-shm", names)
        with closing(sqlite3.connect(self.new / "delivery.sqlite3")) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])

    def test_records_still_in_the_wal_of_a_running_ledger_are_carried_over(self):
        self.make_old()
        hold = sqlite3.connect(self.old / "delivery.sqlite3")
        self.addCleanup(hold.close)
        hold.execute("PRAGMA journal_mode = WAL")
        hold.execute("PRAGMA wal_autocheckpoint = 0")
        hold.execute("INSERT INTO settings VALUES (?, ?)", ("late", json.dumps({"id": "late", "path": f"{self.old}/starts/late"})))
        hold.commit()
        self.assertTrue((self.old / "delivery.sqlite3-wal").stat().st_size > 0)
        self.migrate()
        rows = dict(self.ledger_rows(self.new)["settings"])
        self.assertIn("late", rows)
        self.assertIn(f"{self.new}/starts/late", rows["late"])

    def test_an_app_that_the_ledger_has_never_heard_of_is_still_copied(self):
        self.make_old()
        (self.old / "starts/unregistered").mkdir()
        (self.old / "starts/unregistered/draft.txt").write_text("keep me")
        self.migrate()
        self.assertEqual((self.new / "starts/unregistered/draft.txt").read_text(), "keep me")

    def test_a_place_without_a_ledger_is_copied_too(self):
        self.old.mkdir(parents=True)
        (self.old / "delivery-workspace.json").write_text('{"apps": []}')
        report = self.migrate()
        self.assertEqual(report["state"], "applied")
        self.assertEqual((self.new / "delivery-workspace.json").read_text(), '{"apps": []}')
        self.assertFalse((self.new / "delivery.sqlite3").exists())

    def test_an_empty_folder_in_the_way_is_replaced(self):
        self.make_old()
        self.new.mkdir()
        self.assertEqual(self.migrate()["state"], "applied")
        self.assertTrue((self.new / "delivery.sqlite3").is_file())

    def test_the_sample_place_is_moved_too_unless_skipped(self):
        self.make_old()
        old_sample = self.support / "StoreGate Prototype"
        old_sample.mkdir()
        (old_sample / "release-progress.json").write_text('{"steps": 1}')
        self.migrate()
        self.assertEqual((self.support / "LaunchTower Prototype/release-progress.json").read_text(), '{"steps": 1}')
        self.assertTrue((old_sample / "release-progress.json").is_file())

    def test_the_sample_place_is_left_when_skipped_or_when_the_new_one_has_data(self):
        self.make_old()
        old_sample = self.support / "StoreGate Prototype"
        old_sample.mkdir()
        (old_sample / "release-progress.json").write_text('{"steps": 1}')
        self.migrate(skip_sample=True)
        self.assertFalse((self.support / "LaunchTower Prototype").exists())
        self.assertEqual(migration.migrate_sample(old_sample, self.support / "LaunchTower Prototype", True)["state"], "applied")
        self.assertEqual(migration.migrate_sample(old_sample, self.support / "LaunchTower Prototype", True)["state"], "already_present")

    def test_a_comparison_mismatch_switches_nothing_and_cleans_up(self):
        self.make_old()
        before = tree_state(self.old)
        with patch("workspace_migration.compare_ledger", return_value=(["台帳の「profiles」の中身が違います"], {})):
            with self.assertRaises(migration.MigrationStopped) as caught:
                self.migrate()
        self.assertIn("切り替えずに止めました", str(caught.exception))
        self.assertFalse(self.new.exists())
        self.assertEqual([], [p.name for p in self.support.iterdir() if "migrating" in p.name])
        self.assertEqual(tree_state(self.old), before)

    def test_a_file_that_differs_after_copying_is_caught(self):
        self.make_old()
        real = migration.shutil.copy2

        def corrupt(source, target, *args, **kwargs):
            result = real(source, target, *args, **kwargs)
            if Path(source).name == "name.txt":
                Path(target).write_text("違う中身\n")
            return result

        with patch("workspace_migration.shutil.copy2", side_effect=corrupt):
            with self.assertRaises(migration.MigrationStopped) as caught:
                self.migrate()
        self.assertIn("name.txt", str(caught.exception))
        self.assertFalse(self.new.exists())

    def test_a_copy_that_fails_midway_leaves_no_new_place(self):
        self.make_old()
        real = migration.shutil.copy2
        calls = []

        def fail_on_third(source, target, *args, **kwargs):
            calls.append(source)
            if len(calls) == 3:
                raise OSError(28, "No space left on device")
            return real(source, target, *args, **kwargs)

        before = tree_state(self.old)
        with patch("workspace_migration.shutil.copy2", side_effect=fail_on_third):
            with self.assertRaises(OSError):
                self.migrate()
        self.assertFalse(self.new.exists())
        self.assertEqual([], [p.name for p in self.support.iterdir() if "migrating" in p.name])
        self.assertEqual(tree_state(self.old), before)

    def test_a_ledger_that_fails_its_integrity_check_is_never_migrated(self):
        self.old.mkdir(parents=True)
        (self.old / "delivery.sqlite3").write_bytes(b"this is not a database" * 100)
        with self.assertRaises(migration.MigrationStopped):
            self.migrate()
        self.assertFalse(self.new.exists())

    def test_a_plain_text_cell_with_the_old_path_is_rewritten_too(self):
        self.make_old()
        with launchtower.database(self.old) as ledger, ledger:
            # JSON ではない素の文字列のセルも、パスだけが書き換わる。
            ledger.execute("INSERT INTO settings VALUES (?, ?)", ("odd", f"{self.old}/starts/odd"))
        report = self.migrate()
        self.assertEqual(report["state"], "applied")
        rows = dict(self.ledger_rows(self.new)["settings"])
        self.assertEqual(rows["odd"], f"{self.new}/starts/odd")

    def test_json_values_that_would_change_shape_are_refused(self):
        rewriter = migration.Rewriter("/a/StoreGate", "/a/LaunchTower")
        # 書き換えが JSON の鍵にも及ぶので、鍵が重なる値は構造が変わる。止める。
        cell = json.dumps({"/a/StoreGate/x": 1, "/a/LaunchTower/x": 2})
        with self.assertRaises(migration.MigrationStopped):
            rewriter.cell(cell)


class CommandLine(Workspace):
    def run_cli(self, *args, **env):
        base = {k: v for k, v in os.environ.items() if not k.startswith(("STOREGATE_", "LAUNCHTOWER_"))}
        out = subprocess.run([sys.executable, str(DELIVERY / "launchtower.py"), *args],
                             capture_output=True, text=True, env={**base, "HOME": str(self.home), **env}, timeout=120)
        return out.returncode, json.loads(out.stdout.strip().splitlines()[-1])

    def test_the_command_defaults_to_a_dry_run_and_creates_no_ledger(self):
        self.make_old()
        code, payload = self.run_cli("migrate-workspace", "--from", str(self.old), "--to", str(self.new))
        self.assertEqual(code, 0)
        self.assertEqual(payload["migration"]["state"], "ready")
        self.assertFalse(self.new.exists())

    def test_apply_through_the_command(self):
        self.make_old()
        before = tree_state(self.old)
        code, payload = self.run_cli("migrate-workspace", "--apply", "--from", str(self.old), "--to", str(self.new))
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["migration"]["state"], "applied")
        self.assertTrue((self.new / "delivery.sqlite3").is_file())
        self.assertEqual(tree_state(self.old), before)

    def test_the_default_places_are_the_old_and_new_application_support_folders(self):
        self.make_old()
        code, payload = self.run_cli("migrate-workspace")
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["migration"]["from"], str(self.old))
        self.assertEqual(payload["migration"]["to"], str(self.new))

    def test_a_blocked_apply_exits_with_an_error_and_changes_nothing(self):
        self.make_old()
        self.new.mkdir()
        (self.new / "delivery.sqlite3").write_bytes(b"keep")
        code, payload = self.run_cli("migrate-workspace", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("error", payload)
        self.assertEqual((self.new / "delivery.sqlite3").read_bytes(), b"keep")

    def test_other_commands_follow_the_new_resolution_rule(self):
        self.make_old()
        code, _ = self.run_cli("defaults", "--regions", "worldwide")
        self.assertEqual(code, 0)
        self.assertFalse(self.new.exists(), "旧保存先に記録があるあいだは、新しい保存先を勝手に作らない")
        self.assertIn("release_defaults", dict(self.ledger_rows(self.old)["settings"]))
        self.run_cli("migrate-workspace", "--apply")
        code, _ = self.run_cli("defaults", "--regions", "unset")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(dict(self.ledger_rows(self.new)["settings"])["release_defaults"])["regions"], None)
        self.assertEqual(json.loads(dict(self.ledger_rows(self.old)["settings"])["release_defaults"])["regions"], "worldwide",
                         "移行後の変更は新しい保存先だけに入り、旧保存先は変わらない")


if __name__ == "__main__":
    unittest.main()
