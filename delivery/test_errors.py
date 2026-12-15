from http.client import IncompleteRead
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import launchtower
from stores import Client, StoreError

ENGINE = Path(__file__).with_name("launchtower.py")


class ErrorReportTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def run_engine(self, *arguments):
        result = subprocess.run([sys.executable, "-B", ENGINE, "--workspace", self.folder / "state", *arguments],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 1, result.stderr)
        return json.loads(result.stdout)["error"]

    def test_broken_input_file_is_named_with_its_line(self):
        source = self.folder / "profile.json"
        source.write_text('{\n  "id": ,\n}')
        message = self.run_engine("register", str(source))
        self.assertIn("profile.json の2行目", message)

    def test_missing_input_file_is_named(self):
        self.assertIn("absent.json", self.run_engine("register", str(self.folder / "absent.json")))

    def test_corrupt_database_is_reported_and_kept(self):
        database = self.folder / "state" / "delivery.sqlite3"
        database.parent.mkdir()
        database.write_bytes(b"not a database" * 100)
        self.assertIn("壊れています", self.run_engine("list"))
        self.assertEqual(database.read_bytes(), b"not a database" * 100)

    def test_unexpected_exception_still_returns_json_without_its_text(self):
        argv = ["launchtower.py", "--workspace", str(self.folder), "list"]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(launchtower, "execute", side_effect=RuntimeError("secret-value")), \
                mock.patch("sys.stdout") as out, mock.patch("sys.stderr") as err:
            self.assertEqual(launchtower.main(), 1)
        printed = "".join(call.args[0] for stream in (out, err) for call in stream.write.call_args_list)
        self.assertIn("RuntimeError", printed)
        self.assertNotIn("secret-value", printed)

    def test_cut_off_response_to_a_write_is_an_unknown_outcome(self):
        client = Client.__new__(Client)
        client.minter, client._token, client.base = None, "t", "https://example.invalid"
        client.opener = mock.Mock()
        client.opener.open.side_effect = IncompleteRead(b"")
        with self.assertRaises(StoreError) as caught:
            client.request("/v1/apps", "POST", {})
        self.assertIn("再照会", str(caught.exception))
        self.assertTrue(caught.exception.uncertain)


if __name__ == "__main__":
    unittest.main()
