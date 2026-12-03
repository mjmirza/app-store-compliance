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


if __name__ == "__main__":
    unittest.main()
