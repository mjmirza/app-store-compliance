"""LAUNCHTOWER_ の環境変数と、旧名 STOREGATE_ の併読。"""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import envnames

DELIVERY = Path(__file__).resolve().parent


class EnvNames(unittest.TestCase):
    def test_new_name_wins_when_both_are_set(self):
        env = {"LAUNCHTOWER_X": "new", "STOREGATE_X": "old"}
        self.assertEqual(envnames.get("LAUNCHTOWER_X", environ=env), "new")

    def test_old_name_is_read_while_the_new_one_is_unset_or_blank(self):
        self.assertEqual(envnames.get("LAUNCHTOWER_X", environ={"STOREGATE_X": "old"}), "old")
        self.assertEqual(envnames.get("LAUNCHTOWER_X", environ={"LAUNCHTOWER_X": "", "STOREGATE_X": "old"}), "old")
        self.assertEqual(envnames.get("LAUNCHTOWER_X", environ={"LAUNCHTOWER_X": "  ", "STOREGATE_X": "old"}), "old")

    def test_default_when_neither_is_set(self):
        self.assertEqual(envnames.get("LAUNCHTOWER_X", environ={}), "")
        self.assertEqual(envnames.get("LAUNCHTOWER_X", "fallback", environ={"STOREGATE_X": " "}), "fallback")

    def test_a_name_without_the_prefix_has_no_old_name(self):
        self.assertIsNone(envnames.old_name("HOME"))
        self.assertEqual(envnames.both("HOME"), ("HOME",))
        self.assertEqual(envnames.get("HOME", environ={"STOREGATE_HOME": "x"}), "")

    def test_both_lists_the_new_and_the_old_name(self):
        self.assertEqual(envnames.both("LAUNCHTOWER_WAIVERS"), ("LAUNCHTOWER_WAIVERS", "STOREGATE_WAIVERS"))

    def test_the_process_environment_is_the_default_source(self):
        with patch.dict(os.environ, {"STOREGATE_ENVNAMES_PROBE": "old"}, clear=False):
            os.environ.pop("LAUNCHTOWER_ENVNAMES_PROBE", None)
            self.assertEqual(envnames.get("LAUNCHTOWER_ENVNAMES_PROBE"), "old")
            with patch.dict(os.environ, {"LAUNCHTOWER_ENVNAMES_PROBE": "new"}):
                self.assertEqual(envnames.get("LAUNCHTOWER_ENVNAMES_PROBE"), "new")


class EveryReaderFollowsBothNames(unittest.TestCase):
    """旧名しか渡さない認証ランナーの設定でも、各所が同じ値を読む。"""

    def test_review_contact_signin_and_play_contact(self):
        import stores
        old = {"STOREGATE_REVIEW_CONTACT_FIRST_NAME": "Test", "STOREGATE_REVIEW_CONTACT_LAST_NAME": "User",
               "STOREGATE_REVIEW_CONTACT_PHONE": "+81000000000", "STOREGATE_REVIEW_CONTACT_EMAIL": "review@example.com",
               "STOREGATE_REVIEW_SIGNIN_NAME": "reviewer", "STOREGATE_REVIEW_SIGNIN_PASSWORD": "fixture-only",
               "STOREGATE_PLAY_CONTACT_EMAIL": "play@example.com", "STOREGATE_PLAY_CONTACT_PHONE": "+81000000001",
               "STOREGATE_PLAY_CONTACT_WEBSITE": "https://example.com/support"}
        with patch.dict(os.environ, old, clear=True):
            self.assertEqual(stores.review_contact_from_env()["contactEmail"], "review@example.com")
            self.assertEqual(stores.review_signin_from_env()["demoAccountName"], "reviewer")
            self.assertEqual(stores.play_contact_from_env()["contactWebsite"], "https://example.com/support")
        new = {name.replace("STOREGATE_", "LAUNCHTOWER_"): value for name, value in old.items()}
        new["LAUNCHTOWER_REVIEW_CONTACT_EMAIL"] = "other@example.com"
        with patch.dict(os.environ, {**old, **new}, clear=True):
            self.assertEqual(stores.review_contact_from_env()["contactEmail"], "other@example.com")

    def test_pages_contact_email_and_key_path(self):
        import appleauth
        import policy_pages
        self.assertEqual(policy_pages.email_from_env({"STOREGATE_PAGES_CONTACT_EMAIL": "pages@example.com"}), "pages@example.com")
        self.assertEqual(policy_pages.email_from_env({"LAUNCHTOWER_PAGES_CONTACT_EMAIL": "pages@example.com"}), "pages@example.com")
        with patch.dict(os.environ, {"STOREGATE_ASC_KEY_PATH": "/no/such/AuthKey_FIXTURE.p8"}, clear=True):
            self.assertEqual(appleauth.envnames.get(appleauth.KEY_PATH_ENV), "/no/such/AuthKey_FIXTURE.p8")


class OldEntryPoint(unittest.TestCase):
    """delivery/storegate.py は本体 launchtower.py をそのまま動かす。"""

    def run_cli(self, name, *args, env=None):
        base = {k: v for k, v in os.environ.items() if not k.startswith(("STOREGATE_", "LAUNCHTOWER_"))}
        return subprocess.run([sys.executable, str(DELIVERY / name), *args], capture_output=True, text=True, env={**base, **(env or {})})

    def test_the_old_entry_gives_the_same_answer_and_exit_code(self):
        new = self.run_cli("launchtower.py", "--help")
        old = self.run_cli("storegate.py", "--help")
        self.assertEqual(old.returncode, new.returncode)
        # usage の先頭には起動したファイルの名前が出て、折り返しの位置も変わる。名前と空白をそろえて比べる。
        normal = lambda text, name: " ".join(text.replace(name, "ENGINE").split())
        self.assertEqual(normal(old.stdout, "storegate.py"), normal(new.stdout, "launchtower.py"))
        self.assertEqual(old.returncode, 0)

    def test_an_unknown_command_fails_the_same_way(self):
        new = self.run_cli("launchtower.py", "no-such-command")
        old = self.run_cli("storegate.py", "no-such-command")
        self.assertEqual(old.returncode, new.returncode)
        self.assertNotEqual(old.returncode, 0)

    def test_the_workspace_follows_either_name(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            for variable in ("STOREGATE_WORKSPACE_DIR", "LAUNCHTOWER_WORKSPACE_DIR"):
                answer = self.run_cli("storegate.py", "list", env={variable: folder})
                self.assertEqual(answer.returncode, 0, answer.stderr)
                self.assertTrue((Path(folder) / "delivery.sqlite3").exists(), variable)
                (Path(folder) / "delivery.sqlite3").unlink()


if __name__ == "__main__":
    unittest.main()
