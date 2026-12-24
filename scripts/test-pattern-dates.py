#!/usr/bin/env python3
"""Tests the pattern date rules in pattern-dates.py and validate.py, in both directions."""

import copy
import importlib.util
import unittest
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
TODAY = "2026-12-24"


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


dates = load("pattern-dates")
validate = load("validate")


def rule(pid="A", **over):
    base = {
        "id": pid,
        "platform": "apple",
        "guideline": "2.1",
        "title": "Title",
        "fix": "Fix",
        "added": "2026-06-06",
        "last_changed": "2026-07-26",
    }
    base.update(over)
    return base


def data(*rules):
    return {"patterns": [copy.deepcopy(r) for r in rules]}


class TestCheck(unittest.TestCase):
    def check(self, new, old):
        return dates.problems(data(*new), data(*old), TODAY)

    def test_unchanged_passes(self):
        self.assertEqual(self.check([rule()], [rule()]), [])

    def test_edit_without_new_date_fails(self):
        for field in ("title", "fix", "guideline", "platform"):
            found = self.check([rule(**{field: "Other"})], [rule()])
            self.assertEqual(len(found), 1, field)
            self.assertIn("was edited", found[0])

    def test_new_field_without_new_date_fails(self):
        self.assertEqual(len(self.check([rule(signals=["x"])], [rule()])), 1)

    def test_edit_with_new_date_passes(self):
        self.assertEqual(self.check([rule(fix="Other", last_changed="2026-12-20")], [rule()]), [])

    def test_second_edit_on_the_same_day_passes(self):
        old = rule(last_changed=TODAY)
        self.assertEqual(self.check([rule(fix="Other", last_changed=TODAY)], [old]), [])

    def test_new_date_without_edit_fails(self):
        self.assertIn("text is the same", self.check([rule(last_changed=TODAY)], [rule()])[0])

    def test_moved_added_day_fails(self):
        self.assertIn("added day", self.check([rule(added="2026-06-07")], [rule()])[0])

    def test_new_rule_passes(self):
        self.assertEqual(self.check([rule(), rule("B")], [rule()]), [])

    def test_unreadable_base_is_an_error(self):
        with self.assertRaises(SystemExit):
            dates.load_base("no-such-ref")


class TestStamp(unittest.TestCase):
    def test_only_new_and_edited_rules_are_dated(self):
        fresh = rule("C")
        del fresh["added"], fresh["last_changed"]
        now = data(rule("A"), rule("B", fix="Other"), fresh)
        old = data(rule("A"), rule("B"))
        self.assertEqual(dates.stamp(now, old, TODAY), ["B", "C"])
        got = [(p["added"], p["last_changed"]) for p in now["patterns"]]
        want = [("2026-06-06", "2026-07-26"), ("2026-06-06", TODAY), (TODAY, TODAY)]
        self.assertEqual(got, want)
        self.assertEqual(dates.problems(now, old, TODAY), [])


class TestPage(unittest.TestCase):
    def test_newest_first_and_pipes_escaped(self):
        text = dates.page(data(rule("OLD"), rule("NEW", last_changed=TODAY, title="a | b")))
        self.assertLess(text.index("`NEW`"), text.index("`OLD`"))
        self.assertIn("a \\| b", text)


class TestValidator(unittest.TestCase):
    def errors(self, **over):
        validate.errors.clear()
        validate.validate_pattern_dates(rule(**over), "A", date(2026, 12, 24))
        return list(validate.errors)

    def test_good_dates_pass(self):
        self.assertEqual(self.errors(), [])

    def test_bad_dates_fail(self):
        self.assertIn("invalid", self.errors(added="June 2026")[0])
        self.assertIn("future", self.errors(last_changed="2026-12-25")[0])
        self.assertIn("before added", self.errors(last_changed="2026-06-05")[0])

    def test_both_fields_are_required(self):
        self.assertLessEqual({"added", "last_changed"}, set(validate.REQUIRED_PATTERN))


if __name__ == "__main__":
    unittest.main()
