#!/usr/bin/env python3
"""Tests the deadline rules in validate.py (#660, #661): a passed deadline needs an
owner, the effective, mandatory, and enforcement dates must be in order, and every
entry names its source and the day it was last read."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def day(offset):
    return (datetime.now(timezone.utc).date() + timedelta(days=offset)).strftime(
        "%Y-%m-%d"
    )


def entry(**over):
    base = {
        "id": "TEST-ENTRY",
        "jurisdiction": "Test",
        "law": "Test Act",
        "requirement": "Fixture",
        "effective_date": day(100),
        "grace_period": "none",
        "mandatory_date": day(100),
        "enforcement_date": day(100),
        "affected_repository_sections": "docs/APPLE.md",
        "priority": "high",
        "source_url": "https://example.org/act",
        "verified_on": day(-1),
    }
    base.update(over)
    return base


def run(*entries, flags=()):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "deadlines.json")
        with open(path, "w") as f:
            json.dump({"deadlines": list(entries)}, f)
        env = dict(os.environ, DEADLINES_FILE=path)
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py"), *flags]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return result.returncode, result.stdout + result.stderr


class TestPassedDeadlineNeedsOwner(unittest.TestCase):
    def test_passed_without_owner_fails(self):
        d = day(-8)
        rc, out = run(entry(effective_date=d, mandatory_date=d, enforcement_date=d))
        self.assertEqual(rc, 1, out)
        self.assertIn("passed", out)
        self.assertIn("absorbed_into", out)

    def test_passed_with_owner_is_ok(self):
        d = day(-8)
        rc, out = run(
            entry(
                effective_date=d,
                mandatory_date=d,
                enforcement_date=d,
                absorbed_into="docs/APPLE.md",
            )
        )
        self.assertEqual(rc, 0, out)

    def test_empty_owner_counts_as_missing(self):
        d = day(-8)
        rc, out = run(
            entry(
                effective_date=d,
                mandatory_date=d,
                enforcement_date=d,
                absorbed_into="  ",
            )
        )
        self.assertEqual(rc, 1, out)

    def test_seven_day_grace(self):
        d = day(-7)
        rc, out = run(entry(effective_date=d, mandatory_date=d, enforcement_date=d))
        self.assertEqual(rc, 0, out)
        self.assertIn("warning", out)

    def test_a_user_audit_only_warns_about_a_passed_deadline(self):
        # The calendar alone must not stop someone's app audit (release-audit.py --self-check). CI still fails.
        d = day(-30)
        rc, out = run(entry(effective_date=d, mandatory_date=d, enforcement_date=d), flags=("--user-audit",))
        self.assertEqual(rc, 0, out)
        self.assertIn("warn.", out)
        self.assertIn("absorbed_into", out)
        self.assertIn("a warning in a user audit", out)

    def test_a_user_audit_still_fails_on_broken_data(self):
        rc, out = run(entry(effective_date=day(10), mandatory_date=day(5)), flags=("--user-audit",))
        self.assertEqual(rc, 1, out)


class TestDateOrder(unittest.TestCase):
    def test_effective_after_mandatory_fails(self):
        rc, out = run(
            entry(
                effective_date=day(120),
                mandatory_date=day(100),
                enforcement_date=day(130),
            )
        )
        self.assertEqual(rc, 1, out)
        self.assertIn("effective_date", out)

    def test_mandatory_after_enforcement_fails(self):
        rc, out = run(
            entry(
                effective_date=day(90),
                mandatory_date=day(100),
                enforcement_date=day(95),
            )
        )
        self.assertEqual(rc, 1, out)
        self.assertIn("enforcement_date", out)

    def test_ordered_and_equal_dates_are_ok(self):
        rc, out = run(
            entry(
                id="A",
                effective_date=day(90),
                mandatory_date=day(100),
                enforcement_date=day(110),
            ),
            entry(id="B"),
        )
        self.assertEqual(rc, 0, out)

    def test_dead_section_path_fails(self):
        rc, out = run(entry(affected_repository_sections="docs/NO-SUCH-FILE.md section 2"))
        self.assertEqual(rc, 1, out)
        self.assertIn("docs/NO-SUCH-FILE.md", out)

    def test_real_data_is_valid(self):
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        env = {k: v for k, v in os.environ.items() if k != "DEADLINES_FILE"}
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class TestVersionsAgree(unittest.TestCase):
    """VERSION, the data files and CITATION.cff must name one release."""

    def run_with(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "VERSION")
            with open(path, "w") as f:
                f.write(text)
            env = {k: v for k, v in os.environ.items() if k != "DEADLINES_FILE"}
            env["VERSION_FILE"] = path
            cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
            r = subprocess.run(cmd, capture_output=True, text=True, env=env)
        return r.returncode, r.stdout + r.stderr

    def test_mismatch_fails(self):
        rc, out = self.run_with("9.9.9\n")
        self.assertEqual(rc, 1, out)
        self.assertIn("9.9.9", out)
        self.assertIn("CITATION.cff", out)

    def test_real_version_matches(self):
        with open(os.path.join(ROOT, "VERSION")) as f:
            rc, out = self.run_with(f.read())
        self.assertEqual(rc, 0, out)

    @unittest.skipUnless(os.path.isdir(os.path.join(ROOT, ".claude-plugin")), "this fork ships no plugin manifests")
    def test_plugin_manifest_versions_are_checked(self):
        rc, out = self.run_with("9.9.9\n")
        self.assertEqual(rc, 1, out)
        self.assertIn(".claude-plugin/plugin.json says version", out)
        self.assertIn(".codex-plugin/plugin.json says version", out)


# Launch Tower はプラグイン配布物（.claude-plugin/ と skills/）を取り込まないため、配布物がある場合だけ実行する。
@unittest.skipUnless(os.path.isdir(os.path.join(ROOT, "skills")), "this fork ships no plugin skills")
class TestSkillDocsAgree(unittest.TestCase):
    """The classic skill and the plugin skill must point at the same docs."""

    def run_copy(self, edit):
        with tempfile.TemporaryDirectory() as tmp:
            dst = os.path.join(tmp, "repo")
            shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns(".git", "node_modules"))
            edit(dst)
            env = {k: v for k, v in os.environ.items() if k not in ("DEADLINES_FILE", "VERSION_FILE")}
            cmd = [sys.executable, os.path.join(dst, "scripts", "validate.py")]
            r = subprocess.run(cmd, capture_output=True, text=True, env=env)
        return r.returncode, r.stdout + r.stderr

    def drop_doc(self, rel, doc):
        def edit(dst):
            path = os.path.join(dst, rel)
            with open(path, encoding="utf-8") as f:
                text = f.read()
            self.assertIn(doc, text)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text.replace(doc, "the docs"))
        return edit

    def test_doc_missing_from_plugin_skill_fails(self):
        rc, out = self.run_copy(self.drop_doc("skills/app-store-compliance/SKILL.md", "docs/PLATFORM-MECHANICS-2026.md"))
        self.assertEqual(rc, 1, out)
        self.assertIn("agent-os/skill/SKILL.md names docs/PLATFORM-MECHANICS-2026.md", out)

    def test_doc_missing_from_classic_command_fails(self):
        rc, out = self.run_copy(self.drop_doc("agent-os/commands/app-store-audit.md", "docs/MISTAKE-PATTERNS.md"))
        self.assertEqual(rc, 1, out)
        self.assertIn("skills/app-store-audit/SKILL.md names docs/MISTAKE-PATTERNS.md", out)

    def test_unchanged_copy_passes(self):
        rc, out = self.run_copy(lambda dst: None)
        self.assertEqual(rc, 0, out)



class TestSourceProvenance(unittest.TestCase):
    def strip(self, key):
        e = entry()
        del e[key]
        return e

    def test_missing_source_url_fails(self):
        rc, out = run(self.strip("source_url"))
        self.assertEqual(rc, 1, out)
        self.assertIn("source_url", out)

    def test_missing_verified_on_fails(self):
        rc, out = run(self.strip("verified_on"))
        self.assertEqual(rc, 1, out)
        self.assertIn("verified_on", out)

    def test_source_url_must_be_web_address(self):
        rc, out = run(entry(source_url="docs/APPLE.md"))
        self.assertEqual(rc, 1, out)
        self.assertIn("not a web address", out)

    def test_source_url_requires_an_http_host(self):
        for source in ("", "  ", "https://", "https:///act", "http://bad host/act"):
            with self.subTest(source=source):
                rc, out = run(entry(source_url=source))
                self.assertEqual(rc, 1, out)
                self.assertIn("source_url", out)

    def test_complete_web_source_is_accepted(self):
        rc, out = run(entry(source_url="https://example.org/act?article=1#date"))
        self.assertEqual(rc, 0, out)

    def test_bad_verified_on_format_fails(self):
        rc, out = run(entry(verified_on="14 Nov 2026"))
        self.assertEqual(rc, 1, out)
        self.assertIn("verified_on", out)

    def test_future_verified_on_fails(self):
        rc, out = run(entry(verified_on=day(3)))
        self.assertEqual(rc, 1, out)
        self.assertIn("in the future", out)

    def test_stale_source_warns_but_passes(self):
        rc, out = run(entry(verified_on=day(-181)))
        self.assertEqual(rc, 0, out)
        self.assertIn("Re-read", out)

    def test_source_read_exactly_180_days_ago_is_quiet(self):
        rc, out = run(entry(verified_on=day(-180)))
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Re-read", out)

    def test_empty_source_note_fails(self):
        rc, out = run(entry(source_note="  "))
        self.assertEqual(rc, 1, out)
        self.assertIn("source_note", out)

    def test_source_note_is_optional(self):
        rc, out = run(entry())
        self.assertEqual(rc, 0, out)


def run_sizes(*entries):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "sizes.json")
        with open(path, "w") as f:
            json.dump({"version": "0", "screenshot_sizes": list(entries)}, f)
        env = dict(os.environ, SCREENSHOT_SIZES_FILE=path)
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return result.returncode, result.stdout + result.stderr


def size_entry(**over):
    base = {"id": "TEST-SIZE", "family": "apple", "kind": "iphone", "status": "verified", "title": "Test size",
            "sizes": [[100, 200], [200, 100]], "source_url": "https://example.org/sizes", "verified_on": day(-1),
            "source_note": "Fixture"}
    base.update(over)
    return base


def run_play_rules(*entries):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "rules.json")
        with open(path, "w") as f:
            json.dump({"version": "0", "screenshot_rules": list(entries)}, f)
        env = dict(os.environ, PLAY_SCREENSHOT_RULES_FILE=path)
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return result.returncode, result.stdout + result.stderr


def play_entry(**over):
    base = {"id": "TEST-PLAY-PHONE", "family": "google-play", "kind": "phone", "status": "verified", "title": "phone",
            "min_side": 320, "max_side": 3840, "max_ratio": 2.3, "source_url": "https://example.org/play",
            "verified_on": day(-1), "source_note": "Fixture"}
    base.update(over)
    return base


class TestPlayScreenshotRules(unittest.TestCase):
    def test_verified_entries_pass(self):
        rc, out = run_play_rules(play_entry(), play_entry(id="TEST-PLAY-FORMAT", kind="format", title="form", max_bytes=8388608, alpha_allowed=False,
                                                          min_side=None, max_side=None, max_ratio=None))
        self.assertEqual(rc, 0, out)

    def test_a_broken_entry_fails(self):
        for over, word in (({"min_side": "320"}, "whole pixels"), ({"min_side": 4000}, "whole pixels"), ({"max_side": 0}, "whole pixels"),
                           ({"max_ratio": True}, "max_ratio"), ({"max_ratio": 0.5}, "max_ratio"), ({"max_ratio": "2.3"}, "max_ratio"),
                           ({"verified_on": day(3)}, "in the future"), ({"verified_on": None}, "verified_on"),
                           ({"source_url": "docs/GOOGLE-PLAY.md"}, "https"), ({"source_note": " "}, "source_note"), ({"kind": "foldable"}, "must be one of"),
                           ({"status": "maybe"}, "must be verified or unverified"), ({"title": ""}, "missing title")):
            rc, out = run_play_rules(play_entry(**over))
            self.assertEqual(rc, 1, over)
            self.assertIn(word, out, over)

    def test_the_file_form_needs_its_own_numbers(self):
        for over in ({"max_bytes": "8"}, {"max_bytes": 0}, {"alpha_allowed": "no"}):
            rc, out = run_play_rules(play_entry(kind="format", title="form", **{"max_bytes": 8388608, "alpha_allowed": False, **over}))
            self.assertEqual(rc, 1, over)
            self.assertIn("max_bytes", out)

    def test_a_kind_or_an_id_listed_twice_fails(self):
        rc, out = run_play_rules(play_entry(), play_entry(id="OTHER"))
        self.assertEqual(rc, 1, out)
        self.assertIn("a second time", out)
        rc, out = run_play_rules(play_entry(), play_entry(kind="tablet"))
        self.assertEqual(rc, 1, out)
        self.assertIn("listed twice", out)

    def test_an_unverified_entry_states_no_number(self):
        rc, out = run_play_rules(play_entry(status="unverified"))
        self.assertEqual(rc, 1, out)
        self.assertIn("unverified but states", out)
        entry = play_entry(status="unverified")
        for key in ("min_side", "max_side", "max_ratio", "verified_on"):
            del entry[key]
        rc, out = run_play_rules(entry)
        self.assertEqual(rc, 0, out)

    def test_a_stale_read_warns_but_passes(self):
        rc, out = run_play_rules(play_entry(verified_on=day(-181)))
        self.assertEqual(rc, 0, out)
        self.assertIn("Re-read", out)


class TestScreenshotSizes(unittest.TestCase):
    def test_a_verified_entry_passes(self):
        rc, out = run_sizes(size_entry())
        self.assertEqual(rc, 0, out)

    def test_a_broken_entry_fails(self):
        for over, word in (({"sizes": [[100, "200"]]}, "whole pixels"), ({"sizes": []}, "whole pixels"),
                           ({"sizes": [[100, 200], [100, 200]]}, "twice"), ({"verified_on": day(3)}, "in the future"),
                           ({"verified_on": None}, "verified_on"), ({"source_url": "docs/APPLE.md"}, "https"),
                           ({"source_note": " "}, "source_note"), ({"kind": ""}, "missing kind"),
                           ({"display_type": "X"}, "display type")):
            rc, out = run_sizes(size_entry(**over))
            self.assertEqual(rc, 1, over)
            self.assertIn(word, out, over)

    def test_an_unverified_entry_states_no_size(self):
        entry = size_entry(status="unverified")
        rc, out = run_sizes(entry)
        self.assertEqual(rc, 1, out)
        self.assertIn("unverified but states", out)
        del entry["sizes"], entry["verified_on"]
        rc, out = run_sizes(entry)
        self.assertEqual(rc, 0, out)

    def test_a_stale_read_warns_but_passes(self):
        rc, out = run_sizes(size_entry(verified_on=day(-181)))
        self.assertEqual(rc, 0, out)
        self.assertIn("Re-read", out)

    def test_a_required_size_per_kind_passes(self):
        rc, out = run_sizes(size_entry(required=True), size_entry(id="TEST-OTHER", sizes=[[300, 400]]),
                            size_entry(id="TEST-WATCH", kind="watch", sizes=[[50, 60]], required=True,
                                       same_size_across_locales=True))
        self.assertEqual(rc, 0, out)

    def test_a_flag_is_true_or_left_out(self):
        for flag in ("required", "same_size_across_locales"):
            for value in (False, "yes", 1, None):
                rc, out = run_sizes(size_entry(**{flag: value}))
                self.assertEqual(rc, 1, (flag, value))
                self.assertIn("must be true or left out", out, (flag, value))

    def test_an_unverified_entry_states_no_requirement(self):
        for flag in ("required", "same_size_across_locales"):
            entry = size_entry(status="unverified", **{flag: True})
            del entry["sizes"], entry["verified_on"]
            rc, out = run_sizes(entry)
            self.assertEqual(rc, 1, flag)
            self.assertIn("not verified but states a requirement", out, flag)

    def test_a_second_required_size_for_one_kind_fails(self):
        rc, out = run_sizes(size_entry(required=True), size_entry(id="TEST-OTHER", sizes=[[300, 400]], required=True))
        self.assertEqual(rc, 1, out)
        self.assertIn("second required size for kind 'iphone'", out)



def run_creative(change):
    with open(os.path.join(ROOT, "data", "store-creative-assets.json"), encoding="utf-8") as f:
        data = json.load(f)
    change(data)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "creative.json")
        with open(path, "w") as f:
            json.dump(data, f)
        env = dict(os.environ, CREATIVE_ASSETS_FILE=path)
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return result.returncode, result.stdout + result.stderr


class TestCreativeAssets(unittest.TestCase):
    def test_the_real_file_passes(self):
        rc, out = run_creative(lambda data: None)
        self.assertEqual(rc, 0, out)

    def test_a_broken_entry_fails(self):
        first = lambda d: d["creative_assets"][0]
        search = lambda d: d["creative_assets"][1]
        cases = (
            (lambda d: first(d).update(exact_size=[3840, "1646"]), "whole pixels"),
            (lambda d: first(d).update(min_size=[1, 1], max_size=[2, 2]), "either exact_size"),
            (lambda d: search(d).update(min_size=[4000, 2600]), "min not above max"),
            (lambda d: first(d).update(extensions=["PNG"]), "extensions"),
            (lambda d: first(d).update(alpha=True), "alpha"),
            (lambda d: first(d).update(aspect=[21]), "aspect"),
            (lambda d: first(d).update(safe_area={"canvas": [1, 1], "x": 0, "y": 0, "width": 0, "height": 1}), "safe_area"),
            (lambda d: first(d).update(verified_on=day(3)), "in the future"),
            (lambda d: first(d).update(source_url="docs/APPLE.md"), "https"),
            (lambda d: first(d).update(source_note=" "), "source_note"),
            (lambda d: first(d).update(placement="banner"), "placement"),
            (lambda d: first(d).update(iphone_crop=[1, 2]), "crop"),
            (lambda d: first(d).update(status="unverified"), "unverified but states"),
            (lambda d: d["creative_assets"].append(dict(first(d), id="OTHER")), "listed twice"),
        )
        for change, word in cases:
            rc, out = run_creative(change)
            self.assertEqual(rc, 1, word)
            self.assertIn(word, out)

    def test_a_stale_read_warns_but_passes(self):
        rc, out = run_creative(lambda d: [e.update(verified_on=day(-181)) for e in d["creative_assets"]])
        self.assertEqual(rc, 0, out)
        self.assertIn("Re-read", out)


def run_composition(change):
    with open(os.path.join(ROOT, "data", "store-screenshot-composition.json"), encoding="utf-8") as f:
        data = json.load(f)
    change(data)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "composition.json")
        with open(path, "w") as f:
            json.dump(data, f)
        env = dict(os.environ, SCREENSHOT_COMPOSITION_FILE=path)
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return result.returncode, result.stdout + result.stderr


class TestScreenshotComposition(unittest.TestCase):
    def test_the_real_file_passes(self):
        rc, out = run_composition(lambda data: None)
        self.assertEqual(rc, 0, out)

    def test_a_broken_entry_fails(self):
        def rule(rule_id):
            return lambda d: next(e for e in d["composition_rules"] if e["id"] == rule_id)
        share, terms, feature = rule("PLAY-SHOT-TAGLINE-SHARE"), rule("PLAY-SHOT-AVOID-TERMS"), rule("PLAY-FEATURE-GRAPHIC")
        cases = (
            (lambda d: share(d).update(max_share=1.5), "max_share"),
            (lambda d: share(d).pop("max_share"), "without max_share"),
            (lambda d: terms(d).update(terms=["Best", ""]), "list of words"),
            (lambda d: terms(d).update(terms_ja_note="Japanese words"), "Launch Tower's own"),
            (lambda d: terms(d).pop("applies_to"), "applies_to"),
            (lambda d: feature(d).update(size=[1024, "500"]), "two whole pixels"),
            (lambda d: feature(d).update(verified_on=day(3)), "in the future"),
            (lambda d: feature(d).update(source_url="docs/GOOGLE-PLAY.md"), "https"),
            (lambda d: feature(d).update(statement=" "), "statement"),
            (lambda d: feature(d).update(kind="banner"), "kind"),
            (lambda d: feature(d).update(status="unverified"), "unverified but states"),
            (lambda d: d["composition_rules"].append(dict(feature(d))), "listed twice"),
        )
        for change, word in cases:
            rc, out = run_composition(change)
            self.assertEqual(rc, 1, word)
            self.assertIn(word, out)

    def test_a_stale_read_warns_but_passes(self):
        rc, out = run_composition(lambda d: [e.update(verified_on=day(-181)) for e in d["composition_rules"]])
        self.assertEqual(rc, 0, out)
        self.assertIn("Re-read", out)


def run_policy(change):
    with open(os.path.join(ROOT, "data", "policy-sentences.json"), encoding="utf-8") as f:
        data = json.load(f)
    change(data)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "policy.json")
        with open(path, "w") as f:
            json.dump(data, f)
        env = dict(os.environ, POLICY_SENTENCES_FILE=path)
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return result.returncode, result.stdout + result.stderr


class TestPolicySentences(unittest.TestCase):
    def test_the_real_file_passes(self):
        rc, out = run_policy(lambda data: None)
        self.assertEqual(rc, 0, out)

    def test_a_broken_sentence_fails(self):
        first = lambda d: d["sentences"][0]
        cases = (
            (lambda d: first(d).update(ja="本アプリは、決して個人データを集めません。"), "決して"),
            (lambda d: first(d).update(en="The app never collects data."), "never"),
            (lambda d: first(d).update(ja="本アプリは、端末内のみで動きます。"), "のみ"),
            (lambda d: first(d).update(en="This follows GDPR for {app}."), "cites a law"),
            (lambda d: first(d).update(ja="GDPRに従います。{app}"), "cites a law"),
            (lambda d: first(d).update(cause="answer:everything"), "no answer selects"),
            (lambda d: first(d).update(cause="has:phone"), "no answer selects"),
            (lambda d: first(d).update(section="nowhere"), "does not exist"),
            (lambda d: first(d).update(kind="h1"), "must be p or li"),
            (lambda d: first(d).update(en=""), "ja and en"),
            (lambda d: first(d).pop("ja"), "ja and en"),
            (lambda d: first(d).update(en="This page is about {app} on {planet}."), "placeholders"),
            (lambda d: first(d).update(ja="{app}と{secret}", en="{app} and {secret}"), "does not fill"),
            (lambda d: d["sentences"].append(dict(first(d))), "listed twice"),
            (lambda d: d["sections"][0].update(page="blog"), "must be privacy or support"),
            (lambda d: d["data_type_labels"]["health"].update(en="Always private health data"), "Always"),
            (lambda d: d["ui"]["draft_banner"].update(ja="安全な下書きです。"), "安全"),
            (lambda d: d["forbidden"].update(ja=[]), "non-empty list"),
        )
        for change, word in cases:
            rc, out = run_policy(change)
            self.assertEqual(rc, 1, word)
            self.assertIn(word.lower(), out.lower())

    def test_a_broken_requirement_fails(self):
        first = lambda d: d["requirements"][0]
        cases = (
            (lambda d: first(d).update(source_url="docs/APPLE.md"), "https"),
            (lambda d: first(d).update(store="huawei"), "must be apple or google"),
            (lambda d: first(d).update(status="maybe"), "must be verified or unverified"),
            (lambda d: first(d).update(verified_on=day(3)), "in the future"),
            (lambda d: first(d).update(verified_on="yesterday"), "YYYY-MM-DD"),
            (lambda d: first(d).update(fact=" "), "needs a fact"),
            (lambda d: first(d).update(source_note=""), "source_note"),
            (lambda d: first(d).update(status="unverified"), "unverified but states"),
            (lambda d: d["requirements"].append(dict(first(d))), "listed twice"),
        )
        for change, word in cases:
            rc, out = run_policy(change)
            self.assertEqual(rc, 1, word)
            self.assertIn(word.lower(), out.lower())

    def test_an_unverified_requirement_states_nothing_and_passes(self):
        def change(data):
            entry = data["requirements"][0]
            entry["status"] = "unverified"
            del entry["fact"], entry["verified_on"]
        rc, out = run_policy(change)
        self.assertEqual(rc, 0, out)

    def test_a_stale_read_warns_but_passes(self):
        rc, out = run_policy(lambda d: [e.update(verified_on=day(-181)) for e in d["requirements"]])
        self.assertEqual(rc, 0, out)
        self.assertIn("Re-read", out)


def run_previews(change):
    with open(os.path.join(ROOT, "data", "store-app-preview-specs.json"), encoding="utf-8") as f:
        data = json.load(f)
    change(data)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "previews.json")
        with open(path, "w") as f:
            json.dump(data, f)
        env = dict(os.environ, APP_PREVIEW_SPECS_FILE=path)
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return result.returncode, result.stdout + result.stderr


class TestAppPreviewSpecs(unittest.TestCase):
    def test_the_real_file_passes(self):
        rc, out = run_previews(lambda data: None)
        self.assertEqual(rc, 0, out)

    def test_a_broken_fact_fails(self):
        cases = (
            (lambda d: d["limits"].update(max_megabytes="500"), "whole numbers"),
            (lambda d: d["limits"].update(min_seconds=40), "above its maximum"),
            (lambda d: d["limits"].update(extensions=["mov"]), "extensions"),
            (lambda d: d["limits"].update(verified_on=day(3)), "in the future"),
            (lambda d: d["limits"].update(source_url="docs/APPLE.md"), "https"),
            (lambda d: d["codecs"][0].update(fourcc="h264x"), "four-character"),
            (lambda d: d["codecs"][0].pop("fourcc_source_url"), "fourcc_source_url"),
            (lambda d: d["codecs"][0].update(source_note=""), "source_note"),
            (lambda d: d["resolutions"][0].update(sizes=[[886, "1920"]]), "whole pixels"),
            (lambda d: d["resolutions"][0].update(sizes=[[886, 1920], [886, 1920]]), "twice"),
            (lambda d: d["resolutions"][0].update(kind="watch"), "kind"),
            (lambda d: d["resolutions"][0].update(status="unverified"), "unverified but states"),
            (lambda d: d["resolutions"].append(dict(d["resolutions"][0])), "listed twice"),
            (lambda d: d["audio"][0].update(video_fourcc="hvc1"), "video_fourcc"),
            (lambda d: d["audio"][0].update(codecs=["aac"]), "four-character codes"),
            (lambda d: d["audio"][0].update(sample_rates=[44.1]), "whole hertz"),
            (lambda d: d["audio"][0].update(channel_layouts=[2]), "channel counts per track"),
            (lambda d: d["audio"][0].update(status="unverified"), "unverified but states"),
            (lambda d: d.pop("limits"), "Failed to parse"),
        )
        for change, word in cases:
            rc, out = run_previews(change)
            self.assertEqual(rc, 1, word)
            self.assertIn(word, out)

    def test_a_stale_read_warns_but_passes(self):
        rc, out = run_previews(lambda d: d["limits"].update(verified_on=day(-181)))
        self.assertEqual(rc, 0, out)
        self.assertIn("Re-read", out)



def run_lookup(change):
    with open(os.path.join(ROOT, "data", "store-lookup-facts.json"), encoding="utf-8") as f:
        data = json.load(f)
    change(data)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "lookup.json")
        with open(path, "w") as f:
            json.dump(data, f)
        env = dict(os.environ, LOOKUP_FACTS_FILE=path)
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return result.returncode, result.stdout + result.stderr


class TestLookupFacts(unittest.TestCase):
    def test_the_real_file_passes(self):
        rc, out = run_lookup(lambda data: None)
        self.assertEqual(rc, 0, out)

    def test_a_broken_fact_fails(self):
        first = lambda d: d["lookup_facts"][0]
        unread = lambda d: next(e for e in d["lookup_facts"] if e["status"] == "unverified")
        cases = (
            (lambda d: first(d).update(source_url="docs/APPLE.md"), "https"),
            (lambda d: first(d).update(endpoint="http://lookup.example.com/"), "endpoint that is not"),
            (lambda d: first(d).pop("endpoint"), "needs the endpoint"),
            (lambda d: first(d).update(fact=""), "needs fact"),
            (lambda d: first(d).update(source_note=""), "needs source_note"),
            (lambda d: first(d).update(verified_on=day(3)), "in the future"),
            (lambda d: first(d).update(status="observed"), "must be verified or unverified"),
            (lambda d: unread(d).update(fact="The country parameter selects a storefront."), "unverified but states"),
            (lambda d: unread(d).update(verified_on=day(0)), "unverified but states"),
            (lambda d: d["lookup_facts"].append(dict(first(d))), "listed twice"),
            (lambda d: d.update(lookup_facts={}), "Failed to parse"),
        )
        for change, word in cases:
            rc, out = run_lookup(change)
            self.assertEqual(rc, 1, word)
            self.assertIn(word, out)

    def test_a_stale_read_warns_but_passes(self):
        rc, out = run_lookup(lambda d: d["lookup_facts"][0].update(verified_on=day(-181)))
        self.assertEqual(rc, 0, out)
        self.assertIn("Re-read", out)


def run_locales(data):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "locales.json")
        with open(path, "w") as f:
            json.dump(data, f)
        env = dict(os.environ, STORE_LOCALES_FILE=path)
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return result.returncode, result.stdout + result.stderr


def locales_data(apple=None, google=None, pairs=None):
    def store(codes, read=day(-1)):
        return {"source_url": "https://example.org/locales", "verified_on": read, "source_note": "Fixture",
                "locales": [{"name": code, "code": code} for code in codes]}
    return {"version": "0", "stores": {"apple": apple or store(["ja", "en-US"]), "google": google or store(["ja-JP", "en-US"])},
            "pairs": [{"apple": "ja", "google": "ja-JP", "basis": "same_name"}] if pairs is None else pairs}


class TestStoreLocales(unittest.TestCase):
    def test_a_read_list_with_matching_pairs_passes(self):
        rc, out = run_locales(locales_data())
        self.assertEqual(rc, 0, out)

    def test_a_pair_must_name_codes_both_lists_have(self):
        rc, out = run_locales(locales_data(pairs=[{"apple": "ja", "google": "ja", "basis": "same_name"}]))
        self.assertEqual(rc, 1, out)
        self.assertIn("google list does not have", out)

    def test_a_code_is_paired_once_and_the_basis_is_named(self):
        twice = [{"apple": "ja", "google": "ja-JP", "basis": "same_name"}, {"apple": "en-US", "google": "ja-JP", "basis": "same_name"}]
        rc, out = run_locales(locales_data(pairs=twice))
        self.assertEqual(rc, 1, out)
        self.assertIn("a second time", out)
        rc, out = run_locales(locales_data(pairs=[{"apple": "ja", "google": "ja-JP"}]))
        self.assertEqual(rc, 1, out)
        self.assertIn("basis", out)

    def test_each_list_needs_its_source_and_read_day(self):
        data = locales_data()
        del data["stores"]["google"]["verified_on"]
        data["stores"]["apple"]["source_url"] = "http://example.org"
        rc, out = run_locales(data)
        self.assertEqual(rc, 1, out)
        self.assertIn("'google' needs verified_on", out)
        self.assertIn("'apple' has a source_url", out)

    def test_an_old_read_warns_and_a_repeated_code_fails(self):
        data = locales_data()
        data["stores"]["apple"]["verified_on"] = day(-400)
        rc, out = run_locales(data)
        self.assertEqual(rc, 0, out)
        self.assertIn("Re-read", out)
        data["stores"]["google"]["locales"].append({"name": "Japanese", "code": "JA-jp"})
        rc, out = run_locales(data)
        self.assertEqual(rc, 1, out)
        self.assertIn("twice", out)



class TestPatternSource(unittest.TestCase):
    """A pattern changed on the strength of a page names it and the day it was read."""

    def check(self, **fields):
        import importlib.util
        spec = importlib.util.spec_from_file_location("validate_mod", os.path.join(ROOT, "scripts", "validate.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.errors.clear(); mod.warnings.clear()
        pattern = {"id": "TEST-PATTERN", **fields}
        mod.validate_pattern_source(pattern, "TEST-PATTERN", datetime.now(timezone.utc).date())
        return list(mod.errors), list(mod.warnings)

    def test_a_pattern_without_a_source_is_quiet(self):
        self.assertEqual(self.check(), ([], []))

    def test_a_sourced_pattern_passes(self):
        self.assertEqual(self.check(source_url="https://example.org/p", verified_on=day(-1), source_note="Read."), ([], []))

    def test_a_source_needs_https_and_a_day(self):
        errors, _ = self.check(source_url="http://example.org/p")
        self.assertTrue(any("https" in e for e in errors), errors)
        self.assertTrue(any("verified_on" in e for e in errors), errors)

    def test_a_day_in_the_future_fails(self):
        errors, _ = self.check(source_url="https://example.org/p", verified_on=day(2))
        self.assertTrue(any("in the future" in e for e in errors), errors)

    def test_a_stale_read_warns(self):
        errors, warnings = self.check(source_url="https://example.org/p", verified_on=day(-181))
        self.assertEqual(errors, [])
        self.assertTrue(any("Re-read" in w for w in warnings), warnings)

    def test_an_empty_note_fails(self):
        errors, _ = self.check(source_url="https://example.org/p", verified_on=day(-1), source_note=" ")
        self.assertTrue(any("source_note" in e for e in errors), errors)


def run_vocabulary(data):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "vocabulary.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        env = dict(os.environ, LISTING_VOCABULARY_FILE=path)
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return result.returncode, result.stdout + result.stderr


def vocabulary_data(**groups):
    names = ("ranking", "future", "other_platforms", "subscription", "terms_words", "curse", "popular_apps")
    data = {"version": "0", "sources": {"page": {"title": "Fixture", "source_url": "https://example.org/rules",
                                                 "verified_on": day(-1), "source_note": "Fixture"}},
            "groups": {n: {"sources": ["page"], "terms": ["word"]} for n in names}}
    data["groups"].update(groups)
    return data


class TestListingVocabulary(unittest.TestCase):
    def test_a_complete_word_list_passes(self):
        rc, out = run_vocabulary(vocabulary_data())
        self.assertEqual(rc, 0, out)

    def test_a_word_not_in_nfkc_lower_case_fails(self):
        # A full-width or upper-case word never matches the normalized listing text.
        rc, out = run_vocabulary(vocabulary_data(ranking={"sources": ["page"], "terms": ["ＮＯ．１"]}))
        self.assertEqual(rc, 1, out)
        self.assertIn("NFKC lower case", out)

    def test_a_missing_group_and_an_unknown_source_fail(self):
        data = vocabulary_data(future={"sources": ["nowhere"], "terms": ["coming soon"]})
        del data["groups"]["curse"]
        rc, out = run_vocabulary(data)
        self.assertEqual(rc, 1, out)
        self.assertIn("no group 'curse'", out)
        self.assertIn("unknown source 'nowhere'", out)

    def test_a_source_without_a_read_day_fails(self):
        data = vocabulary_data()
        del data["sources"]["page"]["verified_on"]
        rc, out = run_vocabulary(data)
        self.assertEqual(rc, 1, out)
        self.assertIn("verified_on", out)

    def test_a_repeated_word_fails(self):
        rc, out = run_vocabulary(vocabulary_data(curse={"sources": ["page"], "terms": ["クソ", "クソ"]}))
        self.assertEqual(rc, 1, out)
        self.assertIn("twice", out)
def run_with(db_path, **env_extra):
    env = dict(os.environ, DEADLINES_FILE=db_path, **env_extra)
    cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
    result = subprocess.run(cmd, capture_output=True, env=env)
    return result.returncode, (result.stdout + result.stderr).decode("utf-8", "replace")


class TestDataFilesReadAsUtf8(unittest.TestCase):
    """#2330: validate.py opens the data files as UTF-8, not the platform default."""

    def _db(self, tmp, law):
        path = os.path.join(tmp, "deadlines.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(
                {"deadlines": [entry(law=law)]}, f, ensure_ascii=False, indent=2
            )
        return path

    def test_non_ascii_entry_validates(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = run_with(self._db(tmp, "Act 改正 第56号"))
        self.assertEqual(rc, 0, out)

    def test_no_default_encoding_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = run_with(
                self._db(tmp, "Test Act"), PYTHONWARNDEFAULTENCODING="1"
            )
        self.assertEqual(rc, 0, out)
        self.assertNotIn("EncodingWarning", out)

    def test_non_ascii_id_is_read_exactly(self):
        # A wrong decoding still validates, so check the id the validator echoes back.
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "deadlines.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"deadlines": [entry(id="ACTE-\u00e9-1", verified_on="2026-13-40")]}, f, ensure_ascii=False)
            rc, out = run_with(path, PYTHONIOENCODING="utf-8")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("deadline 'ACTE-\u00e9-1' has invalid verified_on", out)


if __name__ == "__main__":
    unittest.main()
