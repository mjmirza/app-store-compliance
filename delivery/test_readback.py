"""Store and device readback never reports a match it did not observe."""
import io
import json
import subprocess
import unittest
from unittest.mock import MagicMock, patch

from adb_inventory import connected_devices
from readback import android_app, device_readback, ios_app, store_readback
from stores import StoreError

RELEASE = {"version": "1.2", "build": "7"}
DUMP = b"""Packages:
  Package [com.example.app] (abc123):
    versionCode=7 minSdk=26 targetSdk=36
    versionName=1.2
  Package [com.example.app.debug] (def456):
    versionCode=99 minSdk=26
    versionName=9.9
"""


def apps(*rows):
    return json.dumps({"result": {"apps": list(rows)}})


def installed(version="1.2", build="7"):
    return {"bundleIdentifier": "com.example.app", "version": version, "bundleVersion": build}


class ParserTests(unittest.TestCase):
    def test_ios_app(self):
        self.assertEqual(ios_app(apps(installed(build=7)), "com.example.app"), ("1.2", "7"))
        self.assertIsNone(ios_app(apps(installed()), "com.example.other"))
        for output in (apps(installed(), installed()), apps(installed(version=True)), apps(installed(build=None))):
            with self.subTest(output=output), self.assertRaises(ValueError):
                ios_app(output, "com.example.app")

    def test_android_app_reads_only_the_exact_package(self):
        self.assertEqual(android_app(DUMP, "com.example.app"), ("1.2", "7"))
        long_code = DUMP.replace(b"versionCode=7 ", b"longVersionCode=4294967303 versionCode=7 ")
        self.assertEqual(android_app(long_code, "com.example.app"), ("1.2", "4294967303"))

    def test_android_app_absent_or_unreadable(self):
        self.assertIsNone(android_app(b"Unable to find package: com.example.app\n", "com.example.app"))
        self.assertIsNone(android_app(b"Package com.example.app was not found\n", "com.example.app"))
        for dump in (b"", DUMP.replace(b"    versionName=1.2\n", b""), DUMP + DUMP):
            with self.subTest(dump=dump[:20]), self.assertRaises(ValueError):
                android_app(dump, "com.example.app")


class DeviceReadbackTests(unittest.TestCase):
    def read(self, platform="ios", output=b"", code=0, error=None):
        result = subprocess.CompletedProcess([], code, output, b"secret stderr")
        with patch("readback.run", return_value=result, side_effect=error) as run:
            answer = device_readback({"platform": platform, "bundle": "com.example.app"}, RELEASE, "DEVICE")
        self.argv = run.call_args.args[0]
        return answer

    def test_match_and_mismatch(self):
        self.assertEqual(self.read(output=apps(installed()))["outcome"], "matches")
        self.assertEqual(self.argv[:2], ["xcrun", "devicectl"])
        for row in (installed(build="6"), installed(version="1.1")):
            with self.subTest(row=row):
                self.assertEqual(self.read(output=apps(row))["outcome"], "mismatch")

    def test_android_uses_the_selected_device(self):
        self.assertEqual(self.read("android", DUMP)["outcome"], "matches")
        self.assertEqual(self.argv[:3], ["adb", "-s", "DEVICE"])

    def test_not_installed(self):
        self.assertEqual(self.read(output=apps())["outcome"], "not_installed")

    def test_failures_stay_unconfirmed_without_leaking_tool_output(self):
        cases = {
            "exit code": {"code": 1},
            "missing tool": {"error": FileNotFoundError("/private/path")},
            "timeout": {"error": subprocess.TimeoutExpired("adb", 25)},
            "broken json": {"output": b"{secret"},
            "unprintable version": {"output": apps(installed(version="1\u0007"))},
            "build with spaces": {"output": apps(installed(build="7 secret"))},
        }
        for name, arguments in cases.items():
            with self.subTest(name):
                answer = self.read(**arguments)
                self.assertEqual(answer["outcome"], "unconfirmed")
                self.assertNotIn("secret", answer["message"])
                self.assertNotIn("/private", answer["message"])


class StoreReadbackTests(unittest.TestCase):
    def test_phase_selects_the_apple_query(self):
        with patch("readback.Apple") as apple:
            apple.return_value.test_status.return_value = {"state": "IN_BETA_TESTING"}
            apple.return_value.status.return_value = {"state": "READY_FOR_SALE"}
            self.assertEqual(store_readback({"platform": "ios"}, RELEASE, "test")["state"], "IN_BETA_TESTING")
            answer = store_readback({"platform": "ios"}, RELEASE, "production")
        self.assertEqual((answer["state"], answer["outcome"], answer["source"]),
                         ("READY_FOR_SALE", "observed", "app_store_connect_api"))

    def test_android_source(self):
        with patch("readback.Google") as google:
            google.return_value.status.return_value = {"state": "not_observed"}
            answer = store_readback({"platform": "android"}, RELEASE, "test")
        self.assertEqual((answer["source"], answer["version"]), ("play_api", "1.2"))

    def test_errors_are_unconfirmed(self):
        with patch("readback.Apple", side_effect=StoreError("権限がありません", status=403)):
            answer = store_readback({"platform": "ios"}, RELEASE, "test")
        self.assertEqual((answer["outcome"], answer["http_status"]), ("unconfirmed", 403))
        with patch("readback.Apple", side_effect=KeyError("secret")):
            answer = store_readback({"platform": "ios"}, RELEASE, "test")
        self.assertEqual(answer["outcome"], "unconfirmed")
        self.assertNotIn("secret", answer["message"])


class AdbInventoryTests(unittest.TestCase):
    def query(self, reply):
        connection = MagicMock()
        connection.__enter__.return_value = connection
        connection.makefile.return_value = io.BytesIO(reply)
        with patch("adb_inventory.socket.create_connection", return_value=connection) as create:
            result = connected_devices()
        self.assertEqual(create.call_args.args[0], ("127.0.0.1", 5037))
        connection.sendall.assert_called_once_with(b"000ehost:devices-l")
        return result

    @staticmethod
    def reply(text):
        payload = text.encode()
        return b"OKAY" + f"{len(payload):04x}".encode() + payload

    def test_counts_physical_ready_physical_waiting_and_emulators(self):
        text = "A1 device\nA2 unauthorized\nA3 offline\nemulator-5554 device\nemulator-5556 offline\n"
        self.assertEqual(self.query(self.reply(text)), (1, 2, 1))
        self.assertEqual(self.query(self.reply("")), (0, 0, 0))

    def test_bad_replies_are_errors(self):
        for reply in (b"FAIL0000", b"OKAY0010short", self.reply("lonely\n")):
            with self.subTest(reply=reply), self.assertRaises(ValueError):
                self.query(reply)


if __name__ == "__main__":
    unittest.main()
