"""A build that stops says why and what to do next, keeps its output in a log, and never writes a signing value."""
import argparse
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import builds
import preflight
from buildlog import BuildLog, KEEP_LOGS, encoded, excerpt, redact, secret_values
from launchtower import database, execute, save_config

SIGNING_VALUE = "hunter2-signing-value"
ENV_VALUE = "env-only-value-9f3a"


class RedactionTests(unittest.TestCase):
    def test_known_shapes_are_masked(self):
        text = redact("storePassword=abc123\n--ks-pass pass:qwerty\n--keypass zzzzzz\nAuthorization: Bearer abc.def\n"
                      "ref op://vault/item/field\nhttps://user:pw@example.com/x\nperson@example.com\n"
                      "-----BEGIN PRIVATE KEY-----\nMIIabc\n-----END PRIVATE KEY-----\n")
        for value in ("abc123", "qwerty", "zzzzzz", "abc.def", "vault/item", "user:pw", "person@", "MIIabc"):
            self.assertNotIn(value, text)

    def test_ordinary_messages_stay_readable(self):
        line = "Flutter SDKが見つかりません。 lodash@4.17.21 Keystore was tampered with, or password was incorrect"
        self.assertEqual(line, redact(line))

    def test_values_from_the_environment_and_signing_properties_are_masked_without_their_key(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            (repo / "android").mkdir()
            (repo / "android/key.properties").write_text(f"storeFile=/keys/upload.jks\nstorePassword={SIGNING_VALUE}\n")
            values = secret_values(repo, [], {"MY_API_TOKEN": ENV_VALUE, "HOME": "/Users/someone"})
        text = redact(f"got {SIGNING_VALUE} and {ENV_VALUE} from /keys/upload.jks in /Users/someone", values)
        self.assertEqual("got *** and *** from /keys/upload.jks in /Users/someone", text)

    def test_a_long_line_is_masked_in_time_proportional_to_its_length(self):
        import time
        # Before the patterns started at their anchor, 200 KB of word characters took minutes. The aim is under a
        # second per megabyte on an idle machine; the bound leaves room for a loaded one.
        for text in ("a" * 1_000_000, "a@" * 500_000, "a+" * 500_000, "password" * 125_000, "password_x" * 100_000,
                     'password "' * 100_000, "eyJ" * 333_000, "ya29." * 200_000, "http://a:" * 110_000,
                     "pw=" * 333_000, 'password ?: "x" ' * 62_500, '?: "x"' * 166_000,
                     "password=a," * 90_000, "password=" + ", a" * 330_000, "password=" + ", " * 500_000):
            with self.subTest(text=text[:12]):
                started = time.monotonic()
                redact(text)
                self.assertLess(time.monotonic() - started, 5)

    def test_groovy_calls_and_more_variable_names_are_masked(self):
        text = redact("storePassword 'groovy-value'\nkeyPassword \"other-value\"\nstorePassword System.getenv('X')\n"
                      "the password is required\napi_key = 'k-value'")
        for value in ("groovy-value", "other-value", "k-value"):
            self.assertNotIn(value, text)
        self.assertIn("System.getenv('X')", text)
        self.assertIn("the password is required", text)
        env = {"UPLOAD_PW": "pw-value-1", "KEY_PASSPHRASE": "phrase-value", "KEYSTORE_B64": "QUJDREVGR0g=",
               "SIGNING_BASE64": "SUpLTE1OT1A=", "PATH": "/usr/bin"}
        with tempfile.TemporaryDirectory() as folder:
            values = secret_values(folder, [], env)
        for name in ("UPLOAD_PW", "KEY_PASSPHRASE", "KEYSTORE_B64", "SIGNING_BASE64"):
            self.assertIn(env[name], values)
        self.assertNotIn("/usr/bin", values)

    def test_pass_phrases_short_names_kotlin_fallbacks_and_encoded_values_are_masked(self):
        text = redact("pw=pw-word-value\npassphrase: phrase-word-value\nSTORE_PW: upper-pw-value\n"
                      'storePassword = System.getenv("X") ?: "kts-fallback-value"\n'
                      "pwm=1 rpw=2\nval title = name ?: \"Untitled\"\n")
        for value in ("pw-word-value", "phrase-word-value", "upper-pw-value", "kts-fallback-value"):
            self.assertNotIn(value, text)
        # Words that only contain pw, and a fallback with no secret-looking name before it on its line, stay readable.
        self.assertIn("pwm=1 rpw=2", text)
        self.assertIn('val title = name ?: "Untitled"', text)
        secret = "Fk3!pa ss,w;d#9"
        env = {"ANDROID_KEYSTORE_PWD": "pwd-env-value", "SIGNING_PWD_FILE_TEXT": "pwd-mid-value", "STORE_SECRET": secret,
               "PWD": "/Users/someone/project", "OLDPWD": "/Users/someone"}
        with tempfile.TemporaryDirectory() as folder:
            values = secret_values(folder, [], env)
        self.assertIn("pwd-env-value", values)
        self.assertIn("pwd-mid-value", values)
        self.assertNotIn("/Users/someone/project", values)
        import base64
        from urllib.parse import quote, quote_plus
        for form in (quote(secret, safe=""), quote_plus(secret), base64.b64encode(secret.encode()).decode(),
                     base64.urlsafe_b64encode(secret.encode()).decode().rstrip("=")):
            with self.subTest(form=form):
                self.assertEqual("sent p=***", redact("sent p=" + form, values))
        # A long value (a key file) is masked as it is, without its encoded forms.
        with tempfile.TemporaryDirectory() as folder:
            long_values = secret_values(folder, [], {"KEY_CONTENT": "k" * 5000})
        self.assertEqual(["k" * 5000], long_values)

    def test_a_value_with_spaces_or_commas_is_masked_to_the_end_of_its_line(self):
        text = redact("storePassword=foo bar baz\npassword=abc,def\npassword: ghi;jkl\nnext line stays\n"
                      "SigningConfig{name=release, storePassword=mno, keyAlias=upload}\n"
                      "Enter keystore password:\nBUILD FAILED in 3s\n")
        for value in ("foo", "bar", "baz", "abc", "def", "ghi", "jkl", "mno"):
            with self.subTest(value=value):
                self.assertNotIn(value, text)
        # The next line, the next `name=` pair on the same line and a line after a prompt stay readable.
        self.assertIn("next line stays", text)
        self.assertIn("keyAlias=upload}", text)
        self.assertIn("BUILD FAILED in 3s", text)

    def test_signing_properties_deep_in_a_monorepo_are_read(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            four = repo / "apps/mobile/android/app"
            six = repo / "packages/client/apps/store/android/app"
            hidden = repo / "apps/mobile/node_modules/some-lib/android"
            for path in (four, six, hidden):
                path.mkdir(parents=True)
            (four / "signing.properties").write_text("storePassword=four-deep-value\n")
            (six / "key.properties").write_text("keyPassword=six-deep-value\n")
            (hidden / "key.properties").write_text("keyPassword=dependency-value\n")
            values = secret_values(repo, [], {})
        self.assertIn("four-deep-value", values)
        self.assertIn("six-deep-value", values)
        self.assertNotIn("dependency-value", values)

    def test_short_passwords_are_masked_where_they_stand_as_a_word(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            (repo / "android").mkdir()
            (repo / "android/key.properties").write_text("storePassword=abc\nkeyPassword=x9\nkeyAlias=ul\n")
            env = {"STORE_PASSWORD": "q7z", "UPLOAD_PW": "k2", "AUTH_ENABLED": "yes", "NO_AUTH": "1",
                   "SECRET_SCANNING": "on", "API_TOKEN": "t1", "PASSWORD_MIN_LENGTH": "12"}
            values = secret_values(repo, [], env)
        text = redact("signing with abc, q7z and x9 (k2)\nabcd xq7z x99 ok on yes t1 ul line 12", values)
        self.assertEqual("signing with ***, *** and *** (***)\nabcd xq7z x99 ok on yes t1 ul line 12", text)
        # Only password-like names give a short value; a one-character value is never taken.
        for value in ("yes", "1", "on", "t1", "ul", "12"):
            self.assertNotIn(value, values)

    def test_gradle_and_local_properties_give_only_their_secret_looking_values(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            (repo / "android").mkdir()
            (repo / "android/gradle.properties").write_text(
                "org.gradle.jvmargs=-Xmx4g\nandroid.useAndroidX=true\nMYAPP_UPLOAD_STORE_PASSWORD=gradle-secret\n")
            (repo / "android/local.properties").write_text("sdk.dir=/Users/someone/sdk\nMAPS_API_KEY=maps-secret\n")
            values = secret_values(repo, [], {})
        taken = {"gradle-secret", "maps-secret"}
        self.assertEqual(taken | {form for value in taken for form in encoded(value)}, set(values))

    def test_excerpt_prefers_what_went_wrong(self):
        text = "a\n* What went wrong:\nExecution failed\n> reason\n\n* Try:\n> --stacktrace\nBUILD FAILED\n"
        self.assertEqual(["* What went wrong:", "Execution failed", "> reason"], excerpt(text))
        self.assertEqual([f"line{n}" for n in range(12, 20)], excerpt("\n".join(f"line{n}" for n in range(20))))


class LogFileTests(unittest.TestCase):
    def test_owner_only_and_old_logs_are_dropped(self):
        release = {"app": "fixture", "platform": "android", "version": "1", "build": "2", "track": "internal"}
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for _ in range(KEEP_LOGS + 2):
                log = BuildLog(folder, release, (SIGNING_VALUE,))
                log.add("ビルド", ["tool", SIGNING_VALUE], 2, f"x {SIGNING_VALUE}\n".encode())
                paths.append(log.path)
            self.assertEqual(KEEP_LOGS, len(list(log.folder.glob("*.log"))))
            self.assertFalse(paths[0].exists())
            self.assertEqual(0o600, stat.S_IMODE(log.path.stat().st_mode))
            self.assertNotIn(SIGNING_VALUE, log.path.read_text())


class HostTests(unittest.TestCase):
    def host(self, level=b"1\n", processes=b"", memory=b"2097152 /Applications/Big App.app/Contents/MacOS/Big App\n"):
        def run(argv, *args, **kwargs):
            if argv[0] == "sysctl":
                return subprocess.CompletedProcess(argv, 0, level, b"")
            return subprocess.CompletedProcess(argv, 0, memory if argv[-1] == "rss=,comm=" else processes, b"")

        return (patch("builds.run", side_effect=run), patch("builds.shutil.which", return_value="/usr/sbin/sysctl"),
                patch("builds.os.uname", return_value=argparse.Namespace(sysname="Darwin")))

    def problem(self, function, **kwargs):
        first, second, third = self.host(**kwargs)
        with first, second, third:
            return function()

    def test_memory_pressure_says_waiting_helps_and_stops_no_process(self):
        stopped = self.problem(builds.memory_problem, level=b"2\n")
        self.assertEqual("wait", stopped.info["wait"])
        self.assertIn("「注意」（レベル2）", str(stopped))
        self.assertIn("Big App 2.0 GiB", str(stopped))
        self.assertIn("他のプロセスは止めません", str(stopped))
        self.assertIsNone(self.problem(builds.memory_problem))

    def test_waiting_ends_when_the_mac_is_free_or_waiting_cannot_help(self):
        busy = builds.BuildStopped("build_running", "x", "y", wait="wait")
        unknown = builds.BuildStopped("builds_unknown", "x", "y")
        for results, sleeps in (([None], 0), ([busy, busy, None], 2), ([busy, unknown], 1)):
            rows = iter(results)
            with patch("builds.memory_problem", return_value=None), patch("builds.running_build_problem", lambda: next(rows)), \
                    patch("builds.time.sleep") as sleep:
                builds.wait_for_host(60)
            self.assertEqual(sleeps, sleep.call_count)
        with patch("builds.memory_problem") as problem:
            builds.wait_for_host(0)
        problem.assert_not_called()

    def test_unreadable_pressure_is_unknown(self):
        stopped = self.problem(builds.memory_problem, level=b"9\n")
        self.assertEqual("unknown", stopped.info["wait"])
        self.assertIn("不明", str(stopped))

    def test_running_build_is_named_without_its_arguments(self):
        stopped = self.problem(builds.running_build_problem,
                               processes=b"java java -Dsecret=x org.gradle.wrapper.GradleWrapperMain\n")
        self.assertIn("Gradle", str(stopped))
        self.assertNotIn("secret", str(stopped))
        self.assertEqual("wait", stopped.info["wait"])


class PreflightFailureTests(unittest.TestCase):
    """A pre-build check that cannot start or does not finish is recorded as blocked, never a crash."""

    def test_a_command_that_cannot_start_or_does_not_finish_is_recorded(self):
        import json
        from launchtower import audit_build_preflight
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            profile = {"id": "a", "repo": str(root), "targets": {"ios": {"bundle": "com.example.a", "platform": "ios",
                                                                        "build_method": "ci", "preflight": ["./check.sh"]}}}
            release = {"id": "a/ios/1.0/1/production", "app": "a", "platform": "ios", "version": "1.0", "build": "1",
                       "track": "production"}
            target = profile["targets"]["ios"]
            with database(root / "ws") as db:
                save_config(db, "profiles", profile)
                save_config(db, "releases", release)
                for error, words in ((PermissionError(13, "Permission denied"), "Permission denied"),
                                     (subprocess.TimeoutExpired(["./check.sh"], 120, output=f"half {SIGNING_VALUE}".encode()),
                                      "時間内")):
                    with self.subTest(error=type(error).__name__), \
                         patch("launchtower.build_tool_problems", return_value=[]), patch("launchtower.run", side_effect=error), \
                         patch.dict(os.environ, {"MY_SIGNING_PASSWORD": SIGNING_VALUE}):
                        audit_build_preflight(db, profile, release, target, "k-" + words, root / "ws")
                        row = db.execute("SELECT state, data FROM evidence WHERE release=? AND name='build_preflight' AND digest=?",
                                         (release["id"], "k-" + words)).fetchone()
                        self.assertEqual("blocked", row["state"])
                        self.assertIn(words, json.loads(row["data"])["message"])
            for log in (root / "ws" / "logs").rglob("*.log"):
                self.assertNotIn(SIGNING_VALUE, log.read_text())


class ToolPathTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name).resolve()

    def problems(self, **target):
        return preflight.build_tool_problems({"platform": "android", "build_method": "flutter", **target}, self.repo)

    def test_missing_tools_named_by_the_command_are_reported(self):
        gone = self.repo / "build/toolchains/flutter/bin/flutter"
        found = self.problems(build_command=["env", f"FLUTTER_BIN={gone}", "JAVA_HOME=/no/such/jdk",
                                             f"OUTPUT_DIR={self.repo}/out",
                                             "XDG_CONFIG_HOME=/no/such/config", "bash", "scripts/build.sh", "{version}"],
                              bundletool="/no/such/bundletool.jar")
        text = "\n".join(found)
        for name in ("FLUTTER_BIN", "JAVA_HOME", "bundletool", "scripts/build.sh"):
            self.assertIn(name, text)
        self.assertNotIn("OUTPUT_DIR", text)
        self.assertNotIn("XDG_CONFIG_HOME", text)

    def test_present_tools_and_path_lookups_pass(self):
        (self.repo / "run.sh").write_text("")
        self.assertEqual([], self.problems(build_command=["bash", "run.sh", f"FLUTTER_BIN={self.repo}/run.sh"]))
        self.assertEqual([], self.problems(build_method="ci", build_command=["/no/such"]))
        self.assertIn("PATH に見つかりません", self.problems(build_command=["no-such-storegate-tool"])[0])
        self.assertIn("/no/such/op-tool", self.problems(build_command=["sh", "-c", "x"],
                                                       preflight=["/no/such/op-tool"])[0])


class BuildFlowTests(unittest.TestCase):
    """build, resume and doctor through the command layer, with a Gradle-free Flutter-style command."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.folder, self.repo = root / "workspace", root / "repo"
        self.repo.mkdir()
        (self.repo / "key.properties").write_text(f"storePassword={SIGNING_VALUE}\n")
        (self.repo / "build.sh").write_text(f"echo step one\necho 'Flutter SDKが見つかりません。 {SIGNING_VALUE}' >&2\nexit 2\n")
        (self.repo / "bundletool.jar").write_text("")
        for argv in (["init", "-q"], ["add", "."],
                     ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                      "-c", "core.hooksPath=/dev/null", "commit", "-qm", "first"]):
            subprocess.run(["git", *argv], cwd=self.repo, check=True, capture_output=True)
        self.context = database(self.folder)
        self.db = self.context.__enter__()
        self.addCleanup(self.context.__exit__, None, None, None)
        self.target = {"platform": "android", "bundle": "org.example.fixture", "locales": ["ja"],
                       "build_method": "flutter", "build_command": ["bash", "build.sh"],
                       "signer_sha256": "a" * 64, "bundletool": str(self.repo / "bundletool.jar")}
        self.release = {"id": "fixture/android/1.0.0/1/internal", "app": "fixture", "platform": "android",
                        "version": "1.0.0", "build": "1", "track": "internal", "regions": [],
                        "artifact": str(self.repo / "app.aab")}
        self.save()
        jdk = argparse.Namespace(environment=lambda: dict(os.environ))
        for item in (patch("launchtower.resolve_jdk", return_value=jdk),
                     patch("builds.memory_problem", return_value=None),
                     patch("builds.running_build_problem", return_value=None),
                     patch("preflight.memory_problem", return_value=None),
                     patch("preflight.running_build_problem", return_value=None),
                     patch("builds.BUILD_FREE_BYTES", 0)):
            item.start()
            self.addCleanup(item.stop)

    def save(self):
        save_config(self.db, "profiles", {"id": "fixture", "name": "Fixture", "repo": str(self.repo),
                                          "targets": {"android": self.target}})
        save_config(self.db, "releases", self.release)

    def call(self, command, **kwargs):
        return execute(self.folder, self.db, argparse.Namespace(command=command, id=self.release["id"], **kwargs))

    def resume(self, **kwargs):
        data = {"phase": "test", "prepare": False, "store": False, "device": None, "device_id": None, **kwargs}
        return self.call("resume", **data)["resume"]

    def artifact_message(self, checks):
        return next(item["message"] for item in checks if item["name"] == "artifact")

    def test_failed_command_keeps_a_masked_log_and_shows_the_end_of_the_output(self):
        with self.assertRaises(builds.BuildStopped) as caught:
            self.call("build")
        stopped = caught.exception
        self.assertEqual(("build_failed", "unknown"), (stopped.info["code"], stopped.info["wait"]))
        self.assertIn("終了コード 2", str(stopped))
        self.assertIn("Flutter SDKが見つかりません。 ***", str(stopped))
        log = Path(stopped.info["log"])
        self.assertTrue(log.is_relative_to(self.folder / "logs" / "fixture"))
        self.assertIn("step one", log.read_text())
        stored = "".join(row["data"] for row in self.db.execute("SELECT data FROM operations"))
        for text in (str(stopped), log.read_text(), stored):
            self.assertNotIn(SIGNING_VALUE, text)
        later = self.resume()
        self.assertIn("前回のビルド", next(item for item in later["steps"] if item["code"] == "build_failed")["reason"])
        message = self.artifact_message(later["checks"])
        self.assertEqual(1, message.count("前回のビルド"))
        self.assertIn(str(log), message)

    def test_a_1password_sign_in_failure_is_named_and_says_waiting_does_not_help(self):
        (self.repo / "android_signing_1password.py").write_text("")
        (self.repo / "build.sh").write_text(
            "echo 'AUTH_CHECK_FAILED: 認証を確認できません。' >&2\nexit 2\n")
        self.target["build_command"] = ["bash", "build.sh", "android_signing_1password.py"]
        self.save()
        with self.assertRaises(builds.BuildStopped) as caught:
            self.call("build")
        stopped = caught.exception
        self.assertEqual(("build_failed", "decision"), (stopped.info["code"], stopped.info["wait"]))
        self.assertIn("1Password の認証を確認できず", stopped.info["cause"])
        self.assertIn("ロックを解除（サインイン）", stopped.info["next"])
        self.assertNotIn("不明", str(stopped))
        later = self.resume()
        self.assertIn("1Password", self.artifact_message(later["checks"]))

    def test_the_same_message_without_1password_stays_unknown(self):
        (self.repo / "build.sh").write_text("echo 'AUTH_CHECK_FAILED' >&2\nexit 2\n")
        self.save()
        with self.assertRaises(builds.BuildStopped) as caught:
            self.call("build")
        self.assertEqual("unknown", caught.exception.info["wait"])
        self.assertNotIn("1Password", str(caught.exception))

    def test_resume_build_reports_the_failure_and_its_log(self):
        result = self.resume(run=True, build_missing=True)
        entry = next(item for item in result["progress"] if item["check"] == "build")
        self.assertEqual("unconfirmed", entry["outcome"])
        self.assertTrue(Path(entry["log"]).is_file())
        self.assertEqual(1, self.artifact_message(result["checks"]).count("前回のビルド"))
        again = self.resume(run=True, build_missing=True)
        newest = next(item for item in again["progress"] if item["check"] == "build")["log"]
        message = self.artifact_message(again["checks"])
        self.assertEqual(1, message.count("前回のビルド"))
        self.assertIn(newest, message)

    def test_missing_tool_stops_before_anything_runs_and_appears_in_resume_and_doctor(self):
        self.target["build_command"] = ["env", "FLUTTER_BIN=/no/such/flutter", "bash", "build.sh"]
        self.save()
        with self.assertRaises(builds.BuildStopped) as caught:
            self.call("build")
        self.assertEqual(("tool_missing", "decision"), (caught.exception.info["code"], caught.exception.info["wait"]))
        self.assertIn("/no/such/flutter", str(caught.exception))
        self.assertIn("承認", str(caught.exception))
        self.assertFalse((self.folder / "logs").exists())
        step = next(item for item in self.resume()["steps"] if item["code"] == "build_tools")
        self.assertEqual("owner_action", step["category"])
        rows = execute(self.folder, self.db, argparse.Namespace(command="doctor", id=self.release["id"], platform=None))
        row = next(item for item in rows["doctor"]["checks"] if item["name"] == "tool_build_paths")
        self.assertEqual("blocked", row["state"])

    def test_memory_pressure_shows_as_a_waiting_step_while_a_build_is_needed(self):
        stopped = builds.BuildStopped("memory_pressure", "メモリ", "待って再実行してください。", wait="wait")
        with patch("preflight.memory_problem", return_value=stopped):
            step = next(item for item in self.resume()["steps"] if item["code"] == "build_memory")
            self.assertEqual("待って再実行してください。", step["resume_when"])
            (self.repo / "app.aab").write_bytes(b"x")
            self.assertEqual([], preflight.build_readiness(self.target, self.release, self.repo))

    def test_failed_pre_build_check_is_logged_by_prepare_as_well(self):
        self.target["preflight"] = ["bash", "build.sh"]
        self.save()
        with self.assertRaises(builds.BuildStopped) as caught:
            self.call("build")
        self.assertEqual("preflight_failed", caught.exception.info["code"])
        message = next(item["message"] for item in self.resume(prepare=True)["checks"] if item["name"] == "build_preflight")
        self.assertIn("Flutter SDKが見つかりません。 ***", message)
        self.assertIn("ログ: ", message)

    def test_timeout_keeps_what_was_printed(self):
        with self.assertRaises(subprocess.TimeoutExpired) as caught:
            builds.run(["bash", "-c", "echo before; sleep 30"], timeout=1, merge=True)
        self.assertIn(b"before", caught.exception.output)


if __name__ == "__main__":
    unittest.main()
