import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from flight import flight

NON_GATING = {"additional_qa"}


def check(name, state="pass", **extra):
    return {"name": name, "state": state, **extra}


def step(code, state="waiting"):
    return {"code": code, "state": state, "title": code, "reason": "理由"}


def statuses(result):
    return {item["id"]: item["status"] for item in result["systems"]}


class FlightTest(unittest.TestCase):
    def test_unverified_is_never_complete_and_is_not_a_hold(self):
        for state in ("pending", "stale", "not_checked"):
            result = flight("production", [step("source", "blocked")], [check("source", state)], NON_GATING)
            self.assertEqual(statuses(result)["airframe"], "pending", state)
            self.assertEqual(result["state"], "preparing", state)

    def test_empty_system_is_not_counted_as_complete(self):
        result = flight("production", [step("account")], [check("source"), check("account", "pending")], NON_GATING)
        self.assertEqual(statuses(result), {"airframe": "complete", "payload": "none", "control": "pending", "trial": "none"})
        self.assertIn("2系統中1系統", result["headline"])

    def test_observed_problem_holds(self):
        result = flight("production", [step("metadata", "blocked")], [check("metadata", "blocked")], NON_GATING)
        self.assertEqual((result["state"], statuses(result)["payload"]), ("hold", "blocked"))
        self.assertEqual(flight("production", [step("review_feedback", "blocked")], [], NON_GATING)["state"], "hold")

    def test_store_wait_approval_and_publication_stay_distinct(self):
        for code, expected in (("review", "countdown"), ("approval", "go"), ("publication", "confirming"),
                               ("complete", "launched")):
            self.assertEqual(flight("production", [step(code)], [], NON_GATING)["state"], expected)

    def test_test_flight_is_not_a_launch(self):
        result = flight("test", [step("test_complete", "complete")], [], NON_GATING)
        self.assertEqual((result["state"], statuses(result)["trial"]), ("hopped", "complete"))
        waiting = flight("test", [step("installation")], [check("device")], NON_GATING)
        self.assertEqual(statuses(waiting)["trial"], "partial")

    def test_unknown_check_is_kept_and_non_gating_does_not_block(self):
        checks = [check("account"), check("something_new", "pending"), check("qa", "pending", category="additional_qa")]
        result = flight("production", [step("something_new")], checks, NON_GATING)
        self.assertEqual((statuses(result)["control"], statuses(result)["trial"]), ("partial", "none"))


class FreshReleaseTest(unittest.TestCase):
    def test_just_registered_release_is_preparing_not_hold(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            targets = {name: {"bundle": "org.example.f", "build_method": "ci"} for name in ("ios", "android")}
            files = {"profile": {"id": "f", "name": "F", "repo": str(root), "targets": targets}}
            files.update({name: {"app": "f", "version": "1.0", "build": "1", "platform": name, "track": "production",
                                 "price": "free"} for name in targets})
            for name, data in files.items():
                (root / f"{name}.json").write_text(json.dumps(data))

            def run(*args):
                command = [sys.executable, str(Path(__file__).with_name("storegate.py")), "--workspace", str(root / "w"), *args]
                return json.loads(subprocess.run(command, capture_output=True, text=True, check=True).stdout)

            run("register", str(root / "profile.json"))
            for name in targets:
                run("release", str(root / f"{name}.json"))
            for release in run("list")["releases"]:
                for phase, result in release["workflow"]["flight"].items():
                    self.assertEqual(result["state"], "preparing", (release["platform"], phase, result["headline"]))
                    self.assertNotIn("blocked", statuses(result).values(), (release["platform"], phase))


if __name__ == "__main__":
    unittest.main()
