import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from chrome_qa import STEPS, run_checks


class ChromeQA(unittest.TestCase):
    def test_only_compat_gets_minimum(self):
        with tempfile.TemporaryDirectory() as root, patch("chrome_qa.subprocess.run") as run, \
                patch.dict(os.environ, {"CHROME_EXECUTABLE": "current"}):
            folder = Path(root)
            (folder / "extension").mkdir()
            (folder / "extension/manifest.json").write_text('{"minimum_chrome_version":"116"}')
            package = folder / "package.json"
            package.write_text('{"scripts":{}}')
            with self.assertRaises(ValueError):
                run_checks(folder, Path(sys.executable))
            run.assert_not_called()
            package.write_text(json.dumps({"scripts": dict.fromkeys(STEPS, "test")}))
            run_checks(folder, Path(sys.executable))
            self.assertEqual(len(run.call_args_list), len(STEPS) + 1)
            for step, call in zip(STEPS, run.call_args_list[1:]):
                self.assertEqual(call.args[0], ["npm", "run", step])
                self.assertTrue(call.kwargs["check"])
                self.assertEqual(call.kwargs["env"]["CHROME_EXECUTABLE"],
                                 str(Path(sys.executable).resolve()) if step == "test:compat" else "current")
