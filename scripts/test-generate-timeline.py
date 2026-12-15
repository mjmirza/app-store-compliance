#!/usr/bin/env python3
"""Tests generate-timeline.py against a mock set of regulatory deadlines.
Verifies parsing, chronological sorting, console warning detection on stderr,
and markdown document generation without any emojis or emoticons."""

import unittest
import os
import sys
import subprocess
import json
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMP_DB_PATH = os.path.join(ROOT, "data", "regulatory-deadlines-temp-test-timeline.json")
TEMP_OUT_PATH = os.path.join(ROOT, "docs", "REGULATORY-TIMELINE-temp-test.md")


class TestGenerateTimeline(unittest.TestCase):
    def setUp(self):
        # Create a mock json deadlines database with relative dates
        now = datetime.now(timezone.utc)

        # 10 days overdue
        self.overdue_date = (now - timedelta(days=10)).strftime("%Y-%m-%d")
        # distinct dates for the overdue item, so a swapped column cannot pass
        self.overdue_effective = (now - timedelta(days=40)).strftime("%Y-%m-%d")
        self.overdue_enforcement = (now - timedelta(days=3)).strftime("%Y-%m-%d")
        self.upcoming_effective = (now - timedelta(days=20)).strftime("%Y-%m-%d")
        self.upcoming_enforcement = (now + timedelta(days=35)).strftime("%Y-%m-%d")
        # 5 days in the future (approaching)
        self.upcoming_date = (now + timedelta(days=5)).strftime("%Y-%m-%d")
        # 200 days in the future (far future)
        self.future_date = (now + timedelta(days=200)).strftime("%Y-%m-%d")

        self.mock_data = {
            "deadlines": [
                {
                    "id": "TEST-UPCOMING-1",
                    "jurisdiction": "Jurisdiction B",
                    "law": "Upcoming Regulation B",
                    "requirement": "Requirement B",
                    "effective_date": self.upcoming_effective,
                    "grace_period": "25 days",
                    "mandatory_date": self.upcoming_date,
                    "enforcement_date": self.upcoming_enforcement,
                    "affected_repository_sections": "docs/APPLE.md",
                    "priority": "High"
                },
                {
                    "id": "TEST-OVERDUE-1",
                    "jurisdiction": "Jurisdiction A",
                    "law": "Passed Act A",
                    "requirement": "Requirement A",
                    "effective_date": self.overdue_effective,
                    "grace_period": "30 days",
                    "mandatory_date": self.overdue_date,
                    "enforcement_date": self.overdue_enforcement,
                    "affected_repository_sections": ["docs/GOOGLE-PLAY.md"],
                    "priority": "Critical"
                },
                {
                    "id": "TEST-FUTURE-1",
                    "jurisdiction": "Jurisdiction C",
                    "law": "Future Law C",
                    "requirement": "Requirement C",
                    "effective_date": self.future_date,
                    "grace_period": "None",
                    "mandatory_date": self.future_date,
                    "enforcement_date": self.future_date,
                    "affected_repository_sections": "docs/ADVANCED-2026.md",
                    "priority": "Medium"
                }
            ]
        }

        with open(TEMP_DB_PATH, "w") as f:
            json.dump(self.mock_data, f, indent=2)

    def tearDown(self):
        if os.path.exists(TEMP_DB_PATH):
            os.remove(TEMP_DB_PATH)
        if os.path.exists(TEMP_OUT_PATH):
            os.remove(TEMP_OUT_PATH)

    def test_timeline_generation(self):
        # We will temporarily back up the real database and output path
        real_db_path = os.path.join(ROOT, "data", "regulatory-deadlines.json")
        backup_db_path = os.path.join(ROOT, "data", "regulatory-deadlines-backup-timeline.json")

        real_out_path = os.path.join(ROOT, "docs", "REGULATORY-TIMELINE.md")
        backup_out_path = os.path.join(ROOT, "docs", "REGULATORY-TIMELINE-backup.md")

        if os.path.exists(real_db_path):
            os.rename(real_db_path, backup_db_path)
        if os.path.exists(real_out_path):
            os.rename(real_out_path, backup_out_path)

        try:
            # Put our mock database in place of the real database
            os.rename(TEMP_DB_PATH, real_db_path)

            # Run generate-timeline.py
            cmd = [sys.executable, os.path.join(ROOT, "scripts", "generate-timeline.py")]
            result = subprocess.run(cmd, capture_output=True, text=True)

            # Check stderr output warnings
            stderr_output = result.stderr
            self.assertIn("WARNING: Active / Overdue Regulatory Compliance Deadlines Detected:", stderr_output)
            self.assertIn("Passed Act A", stderr_output)
            self.assertIn("WARNING: Approaching Regulatory Compliance Deadlines Detected (Within 90 Days):", stderr_output)
            self.assertIn("Upcoming Regulation B", stderr_output)
            # Far future should not be warned about
            self.assertNotIn("Future Law C", stderr_output)

            # Ensure there are no emojis in the output logs
            for char in stderr_output + result.stdout:
                self.assertLess(
                    ord(char),
                    0x1F600,
                    "Found an emoji or high unicode character in stderr/stdout logs!",
                )

            # Verify markdown file generation
            self.assertTrue(os.path.exists(real_out_path))
            with open(real_out_path, "r") as f:
                md_content = f.read()

            # The full chronological timeline should list Passed Act A (overdue) then Upcoming Regulation B then Future Law C
            # Chronological order search: Passed Act A must appear before Upcoming Regulation B, and Upcoming before Future Law C
            idx_act_a = md_content.find("Passed Act A")
            idx_reg_b = md_content.find("Upcoming Regulation B")
            idx_law_c = md_content.find("Future Law C")

            self.assertNotEqual(idx_act_a, -1, "Passed Act A not found in MD")
            self.assertNotEqual(idx_reg_b, -1, "Upcoming Regulation B not found in MD")
            self.assertNotEqual(idx_law_c, -1, "Future Law C not found in MD")

            self.assertTrue(idx_act_a < idx_reg_b, "Passed Act A should be chronologically before Upcoming Regulation B")
            self.assertTrue(idx_reg_b < idx_law_c, "Upcoming Regulation B should be chronologically before Future Law C")

            # Check for the warning sections
            self.assertIn("Active / Overdue Deadlines (Action Required)", md_content)
            self.assertIn("Approaching Deadlines (Within 90 Days)", md_content)
            # warning and chronological tables carry every date field from the data
            self.assertIn("| Effective Date | Grace Period | Mandatory Date | Enforcement Date | Overdue Days |", md_content)
            self.assertIn("| Effective Date | Grace Period | Mandatory Date | Enforcement Date | Days Remaining |", md_content)
            self.assertIn("| Mandatory Date | Law | Requirement | Jurisdiction | Effective Date | Grace Period | Enforcement Date |", md_content)
            self.assertIn(f"| Requirement A | {self.overdue_effective} | 30 days | {self.overdue_date} | {self.overdue_enforcement} |", md_content)
            self.assertIn(f"| Requirement B | {self.upcoming_effective} | 25 days | {self.upcoming_date} | {self.upcoming_enforcement} |", md_content)
            self.assertIn(f"| {self.overdue_date} | Passed Act A | Requirement A | Jurisdiction A | {self.overdue_effective} | 30 days | {self.overdue_enforcement} |", md_content)

            # Check detailed record fields
            self.assertIn("ID: TEST-OVERDUE-1", md_content)
            self.assertIn("- **Jurisdiction:** Jurisdiction A", md_content)
            self.assertIn("- **Law:** Passed Act A", md_content)
            self.assertIn("- **Requirement:** Requirement A", md_content)
            self.assertIn(f"- **Effective Date:** {self.overdue_effective}", md_content)
            self.assertIn("- **Grace Period:** 30 days", md_content)
            self.assertIn(f"- **Mandatory Date:** {self.overdue_date}", md_content)
            self.assertIn(f"- **Enforcement Date:** {self.overdue_enforcement}", md_content)
            self.assertIn("- **Priority:** CRITICAL", md_content)
            self.assertIn("- **Affected Repository Sections:** docs/GOOGLE-PLAY.md", md_content)

            # Check for list format mapping to string
            self.assertIn("ID: TEST-UPCOMING-1", md_content)
            self.assertIn("- **Affected Repository Sections:** docs/APPLE.md", md_content)

            # Ensure NO emoji is present in the markdown output
            for char in md_content:
                self.assertLess(
                    ord(char),
                    0x1F600,
                    "Found an emoji or high unicode character in generated markdown document!",
                )

        finally:
            # Restore
            if os.path.exists(real_db_path):
                os.remove(real_db_path)
            if os.path.exists(backup_db_path):
                os.rename(backup_db_path, real_db_path)

            if os.path.exists(real_out_path):
                os.remove(real_out_path)
            if os.path.exists(backup_out_path):
                os.rename(backup_out_path, real_out_path)


class TestWarningTextAsUtf8(unittest.TestCase):
    """The warning report contains law names and jurisdictions from the database.
    Those are not always ASCII, so they must survive a cp1252 console pipe."""

    SCRIPT = os.path.join(ROOT, "scripts", "generate-timeline.py")

    def _upcoming(self):
        day = (datetime.now(timezone.utc) + timedelta(days=5)).strftime("%Y-%m-%d")
        row = {
            "id": "TEST-UTF8",
            "jurisdiction": "Türkiye",
            "law": "Act 改正 第56号",
            "requirement": "Fixture",
            "effective_date": day,
            "grace_period": "none",
            "mandatory_date": day,
            "enforcement_date": day,
            "affected_repository_sections": "docs/APPLE.md",
            "priority": "high",
        }
        return json.dumps({"deadlines": [row]}, ensure_ascii=False).encode("utf-8")

    def test_non_ascii_warning_survives_a_cp1252_pipe(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "deadlines.json")
            out = os.path.join(tmp, "timeline.md")
            with open(db, "wb") as f:
                f.write(self._upcoming())
            env = dict(
                os.environ,
                DEADLINES_FILE=db,
                TIMELINE_OUTPUT_FILE=out,
                PYTHONIOENCODING="cp1252",
            )
            result = subprocess.run([sys.executable, self.SCRIPT], capture_output=True, env=env)
        err = result.stderr.decode("utf-8", "replace")
        self.assertEqual(result.returncode, 0, err)
        self.assertIn("改正 第56号".encode("utf-8"), result.stderr)
        self.assertIn("Türkiye".encode("utf-8"), result.stderr)

    def test_non_ascii_output_path_survives_a_cp1252_pipe(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "deadlines.json")
            out_dir = os.path.join(tmp, "改")
            os.mkdir(out_dir)
            with open(db, "wb") as f:
                f.write(self._upcoming())
            env = dict(
                os.environ,
                DEADLINES_FILE=db,
                TIMELINE_OUTPUT_FILE=os.path.join(out_dir, "timeline.md"),
                PYTHONIOENCODING="cp1252",
            )
            result = subprocess.run([sys.executable, self.SCRIPT], capture_output=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        self.assertIn("改".encode("utf-8"), result.stdout)

    # Report each stream's encoding and error handler before and after importing a file.
    STREAMS_CODE = (
        "import importlib.util, sys\n"
        "def state():\n"
        "    return [(s.encoding, s.errors) for s in (sys.stdout, sys.stderr)]\n"
        "before = state()\n"
        "spec = importlib.util.spec_from_file_location('gt', sys.argv[1])\n"
        "spec.loader.exec_module(importlib.util.module_from_spec(spec))\n"
        "sys.__stderr__.write(repr([before, state()]))\n"
    )

    def _streams_around_import(self, path):
        import ast

        # cp1252 with replace on stdout, and Python always gives stderr backslashreplace
        env = dict(os.environ, PYTHONIOENCODING="cp1252:replace")
        result = subprocess.run(
            [sys.executable, "-c", self.STREAMS_CODE, path], capture_output=True, env=env
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        return ast.literal_eval(result.stderr.decode("ascii"))

    def test_import_leaves_the_importer_streams_alone(self):
        before, after = self._streams_around_import(self.SCRIPT)
        self.assertEqual(before[0], ("cp1252", "replace"))
        self.assertEqual(before[1][1], "backslashreplace")
        self.assertEqual(after[0], before[0], "stdout encoding or error handler changed on import")
        self.assertEqual(after[1], before[1], "stderr encoding or error handler changed on import")

    def test_the_import_check_catches_a_reconfigure_at_import(self):
        # Control. A copy that switches the streams to UTF-8 on import must be caught,
        # or the test above would pass whatever the script did.
        import tempfile

        with open(self.SCRIPT, encoding="utf-8") as f:
            source = f.read()
        with tempfile.TemporaryDirectory() as tmp:
            copy = os.path.join(tmp, "gt_reconfigured.py")
            with open(copy, "w", encoding="utf-8") as f:
                f.write(source + "\nuse_utf8_streams()\n")
            before, after = self._streams_around_import(copy)
        self.assertNotEqual(after[0], before[0])
        self.assertNotEqual(after[1], before[1])


if __name__ == "__main__":
    unittest.main()
