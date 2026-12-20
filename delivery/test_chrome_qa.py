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


class ChromeGo(unittest.TestCase):
    def setUp(self):
        import subprocess
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = Path(folder.name).resolve()
        self.repo = self.workspace / "project"
        (self.repo / "extension").mkdir(parents=True)
        (self.repo / "extension/manifest.json").write_text('{"minimum_chrome_version":"116.1"}')
        for args in [["init", "-q"], ["add", "extension"], ["-c", "user.name=QA", "-c", "user.email=test@example.com",
                     "-c", "commit.gpgSign=false", "commit", "-qm", "test"]]:
            subprocess.run(["git", *args], cwd=self.repo, check=True)
        self.chrome = self.workspace / "chrome-browsers/116/chrome"
        self.chrome.parent.mkdir(parents=True)
        self.chrome.touch()

    def test_run_folder_avoids_percent_encoded_paths(self):
        from chrome_rehearsal import run_parent
        self.assertEqual(run_parent(Path("/work/clean")), Path("/work/clean/chrome-runs"))
        self.assertEqual(run_parent(Path("/Library/Application Support")), Path.home() / ".launchtower/chrome-runs")

    def test_folder_only(self):
        from chrome_rehearsal import prepare_run
        archive = self.repo / "dist/test.zip"
        with patch("chrome_rehearsal.rehearse", return_value=(self.workspace, self.repo, archive)) as qa, \
                patch("chrome_draft.browser_script", return_value={}) as script:
            result = prepare_run(self.repo, self.workspace)
            self.assertEqual(qa.call_args.args[0].minimum_chrome, self.chrome)
            self.assertEqual(result["state"], "browser_pending")
            self.assertEqual(script.call_args.args, (self.repo, archive))
            opts = script.call_args.kwargs
            self.assertEqual(opts["qa"]["steps"], list(STEPS))
            self.assertTrue(opts["upload_images"] and opts["apply_privacy"])
            self.assertEqual(opts["apply_distribution"], "public-all-free")
            self.assertFalse(opts["create_new"])

    def test_no_script_after_failed_qa_or_dirty_project(self):
        from chrome_rehearsal import prepare_run
        with patch("chrome_rehearsal.rehearse", side_effect=ValueError("QA")) as qa, \
                patch("chrome_draft.browser_script") as script:
            with self.assertRaisesRegex(ValueError, "QA"):
                prepare_run(self.repo, self.workspace)
            (self.repo / "untracked").touch()
            with self.assertRaisesRegex(ValueError, "未コミット"):
                prepare_run(self.repo, self.workspace)
            qa.assert_called_once()
            script.assert_not_called()


class ChromeDriver(unittest.TestCase):
    def test_readback_and_exit_status_must_agree(self):
        from chrome_driver import result, PAGES
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "draft.json"
            plan = {"package": {"sha256": "digest", "version": "1"}}
            prepared = {"qa": {"commit": "abc"}, "chrome_draft": {"plan": plan, "evidence": str(path)}}
            record = dict(state="draft_verified", preflight="passed", readback=True, crx_matched=True,
                          zip_sha256="digest", version="1", mode="upload", item="a" * 32, qa={"commit": "abc"},
                          pages=list(PAGES), issues=[], differences=0, submitted=False, published=False)
            path.write_text(json.dumps(record))
            self.assertEqual(result(prepared, 0)[0], 0)
            self.assertEqual(result(prepared, 2)[1]["state"], "owner_action")
            self.assertNotEqual(result(prepared, 1)[0], 0)
            for change in [dict(crx_matched=False), dict(qa={}), dict(pages=[]), dict(issues=["warning"]),
                           dict(mode="create"), dict(submitted=True), dict(published=True), dict(zip_sha256="bad")]:
                path.write_text(json.dumps(dict(record, **change)))
                self.assertNotEqual(result(prepared, 0)[0], 0)

    def test_folder_command_defaults_to_live_existing_only(self):
        import launchtower
        with patch("chrome_driver.execute", return_value=(0, {})) as driver:
            launchtower.run_parsed(launchtower.parse(["chrome-go", "/project"]))
            driver.assert_called_once()
            self.assertFalse(driver.call_args.kwargs["create_new"])
        with patch("chrome_rehearsal.prepare_run", return_value={}) as prepare, patch("chrome_driver.execute") as driver:
            launchtower.run_parsed(launchtower.parse(["chrome-go", "/project", "--prepare-only"]))
            prepare.assert_called_once()
            driver.assert_not_called()
