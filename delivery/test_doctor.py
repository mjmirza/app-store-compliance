import argparse
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import preflight
from preflight import tool_checks
from launchtower import database, execute


def by_name(rows):
    return {item["name"]: item for item in rows}


class DoctorTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict(os.environ, {"HOME": home.name}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        for name in ("ANDROID_HOME", "ANDROID_SDK_ROOT", "JAVA_HOME", "APP_STORE_CONNECT_API_KEY_CONTENT"):
            os.environ.pop(name, None)

    def test_missing_tools_say_what_to_do_and_nothing_is_installed_or_started(self):
        with patch("preflight.shutil.which", return_value=None), \
             patch("preflight.subprocess.run") as started, patch("preflight.sys.platform", "linux"), \
             patch("jdk.platform.system", return_value="Linux"):
            rows = by_name(tool_checks(["ios", "android"], {"build_method": "flutter"}))
        started.assert_not_called()
        self.assertEqual("blocked", rows["tool_flutter"]["state"])
        self.assertIn("Mac", rows["tool_xcode"]["next"])
        self.assertFalse(rows["tool_xcode"]["found"])
        self.assertEqual("blocked", rows["tool_jdk"]["state"])
        self.assertEqual("blocked", rows["tool_android_sdk"]["state"])
        self.assertIn("Linux", rows["tool_where"]["message"])

    def test_credentials_are_reported_as_present_without_exposing_values(self):
        secret = "-----BEGIN PRIVATE KEY-----\nSECRETVALUE\n-----END PRIVATE KEY-----"
        with patch.dict(os.environ, {"APP_STORE_CONNECT_API_KEY_CONTENT": secret, "APP_STORE_CONNECT_API_KEY_ID": "KEY1234567",
                                     "APP_STORE_CONNECT_ISSUER_ID": "11111111-2222-3333-4444-555555555555",
                                     "PLAY_REF": "ya29.runner-minted-value"}), \
             patch("preflight.shutil.which", return_value=None):
            rows = tool_checks(["ios", "android"], {"auth_env": "PLAY_REF"})
        text = repr(rows)
        self.assertNotIn("SECRETVALUE", text)
        self.assertNotIn("runner-minted", text)
        states = by_name(rows)
        self.assertEqual("pass", states["tool_apple_key"]["state"])
        self.assertEqual("pass", states["tool_play_credential"]["state"])
        # A key path that names no file is stopped here, without the path, instead of being sent to Google as a token.
        with patch.dict(os.environ, {"PLAY_REF": "/outside/repo/service.json"}), \
             patch("preflight.shutil.which", return_value=None):
            missing = by_name(tool_checks(["android"], {"auth_env": "PLAY_REF"}))["tool_play_credential"]
        self.assertEqual("blocked", missing["state"])
        self.assertNotIn("service.json", repr(missing))
        self.assertNotIn("/outside", repr(missing))

    def test_gh_is_read_offline_from_whether_a_sign_in_file_or_token_exists(self):
        gh = patch("preflight.shutil.which", side_effect=lambda name: "/usr/bin/gh" if name == "gh" else None)
        with tempfile.TemporaryDirectory() as folder, gh, patch("preflight.run_quiet") as network, \
             patch.dict(os.environ, {"GH_CONFIG_DIR": folder}, clear=False):
            for name in ("GH_TOKEN", "GITHUB_TOKEN"):
                os.environ.pop(name, None)
            row = by_name(tool_checks(["ios"]))["tool_gh"]
            self.assertEqual("pending", row["state"])
            self.assertIn("gh auth login", row["next"])
            (Path(folder) / "hosts.yml").write_text("github.com:\n    user: example\n")
            row = by_name(tool_checks(["ios"]))["tool_gh"]
            self.assertEqual("pass", row["state"])
            self.assertIn("pages-connect --check", row["message"])
            self.assertNotIn("example", repr(row))
        network.assert_not_called()

    def test_cli_requires_a_target_and_reports_platforms(self):
        with tempfile.TemporaryDirectory() as folder, database(Path(folder)) as db:
            with self.assertRaises(ValueError):
                execute(Path(folder), db, argparse.Namespace(command="doctor", id=None, platform=None))
            with patch("preflight.shutil.which", return_value=None):
                result = execute(Path(folder), db, argparse.Namespace(command="doctor", id=None, platform=["android", "ios", "ios"]))
        self.assertEqual(["android", "ios"], result["doctor"]["platforms"])


if __name__ == "__main__":
    unittest.main()
