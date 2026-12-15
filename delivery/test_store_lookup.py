import argparse
import json
from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import store_lookup
from store_lookup import check, endpoint
from launchtower import database, execute

ID = "123456789"


def answer(*results, count=None):
    return 200, json.dumps({"resultCount": len(results) if count is None else count, "results": list(results)}).encode()


def app(**changes):
    return {"wrapperType": "software", "kind": "software", "trackId": int(ID), "bundleId": "com.example.app",
            "version": "1.2.0", "currentVersionReleaseDate": "2026-11-30T08:00:00Z", "trackName": "Example App",
            "sellerName": "Example Inc.", "description": "A long description.", "sellerUrl": "https://example.com/",
            "trackViewUrl": "https://apps.example.com/app/id123456789", **changes}


class Recorder:
    """A stand-in for the network: fixed answers per country, and a record of every address asked for."""

    def __init__(self, reply=None, by_country=None):
        self.reply, self.by_country, self.urls = reply, by_country or {}, []

    def __call__(self, url):
        self.urls.append(url)
        country = url.rsplit("country=", 1)[-1]
        return self.by_country.get(country, self.reply if self.reply is not None else answer(app()))


class LookupTests(unittest.TestCase):
    def report(self, reply=None, **options):
        return check(ID, options.pop("country", "jp"), options.pop("version", "1.2.0"),
                     options.pop("bundle", "com.example.app"), fetch=Recorder(reply), **options)

    def test_a_matching_version_and_bundle_has_no_warning(self):
        report = self.report()
        self.assertEqual(("found", "1.2.0", True, True, [], "jp", "2026-11-30T08:00:00Z"),
                         (report["state"], report["version"], report["version_match"], report["bundle_match"],
                          report["warnings"], report["country"], report["released"]))
        self.assertTrue(any("参考" in note for note in report["notes"]))
        self.assertTrue(report["source_url"].startswith("https://developer.apple.com/") and report["verified_on"])
        self.assertTrue(any("国" in note and "遅れ" in note for note in report["notes"]))

    def test_one_get_goes_to_apples_lookup_and_nowhere_else(self):
        recorder = Recorder()
        check(ID, "JP", "1.2.0", "com.example.app", fetch=recorder)
        self.assertEqual([f"https://itunes.apple.com/lookup?id={ID}&country=jp"], recorder.urls)

    def test_a_different_version_is_a_warning_and_the_typed_value_is_not_replaced(self):
        newer = self.report(answer(app(version="1.3.0")))
        self.assertEqual(("found", False, "1.3.0"), (newer["state"], newer["version_match"], newer["version"]))
        self.assertIn("手入力は 1.2.0", newer["warnings"][0])
        self.assertIn("公開情報の方が新しい", newer["warnings"][0])
        older = self.report(answer(app(version="1.1.9")))
        self.assertIn("反映の遅れ", older["warnings"][0])
        odd = self.report(answer(app(version="1.2.0-beta")))
        self.assertEqual(False, odd["version_match"])
        self.assertIn("新旧は比べていません", odd["warnings"][0])
        self.assertEqual([], self.report(answer(app(version="1.2")), version="1.2")["warnings"])

    def test_a_different_bundle_is_a_warning_and_case_does_not_matter(self):
        report = self.report(bundle="com.example.other")
        self.assertEqual((False, True), (report["bundle_match"], report["version_match"]))
        self.assertIn("Bundle ID", report["warnings"][0])
        self.assertTrue(self.report(bundle="COM.Example.App")["bundle_match"])

    def test_without_typed_values_nothing_is_compared(self):
        report = check(ID, "jp", fetch=Recorder())
        self.assertEqual(("found", "1.2.0", []), (report["state"], report["version"], report["warnings"]))
        self.assertNotIn("version_match", report)
        self.assertNotIn("bundle_match", report)

    def test_not_found_says_to_check_the_id_and_the_country(self):
        report = self.report(answer())
        self.assertEqual("not_found", report["state"])
        self.assertNotIn("version", report)
        self.assertIn("国コード", report["warnings"][0])

    def test_more_than_one_result_is_not_resolved_by_picking_one(self):
        report = self.report(answer(app(), app(version="9.9.9")))
        self.assertEqual("ambiguous", report["state"])
        self.assertNotIn("version", report)
        self.assertIn("2 件", report["warnings"][0])

    def test_the_answer_depends_on_the_country_asked(self):
        recorder = Recorder(by_country={"jp": answer(app(version="1.2.0")), "us": answer(app(version="1.1.0")), "de": answer()})
        self.assertEqual([], check(ID, "jp", "1.2.0", fetch=recorder)["warnings"])
        us = check(ID, "us", "1.2.0", fetch=recorder)
        self.assertEqual(("found", "us", False), (us["state"], us["country"], us["version_match"]))
        self.assertIn("この国（us）", us["warnings"][0])
        self.assertEqual("not_found", check(ID, "de", "1.2.0", fetch=recorder)["state"])

    def test_a_failed_request_is_unreachable_never_a_mismatch(self):
        for reply, word in (((None, b""), "ネットワーク"), ((500, b""), "HTTP 500"), ((403, b""), "HTTP 403"), ((302, b""), "HTTP 302")):
            report = self.report(reply)
            self.assertEqual("unreachable", report["state"], reply)
            self.assertIn(word, report["warnings"][0])
            self.assertNotIn("version_match", report)

    def test_an_answer_in_an_unexpected_shape_yields_no_value(self):
        replies = {"not json": (200, b"<html>busy</html>"), "not utf-8": (200, b"\xff\xfe{"), "a list": (200, b"[]"),
                   "results not a list": (200, b'{"resultCount": 1, "results": {}}'),
                   "count disagrees": answer(app(), count=3), "no version": answer({k: v for k, v in app().items() if k != "version"}),
                   "version not text": answer(app(version=120)), "empty version": answer(app(version=" ")),
                   "no bundle": answer(app(bundleId=None)), "another id": answer(app(trackId=987654321)),
                   "not an app": answer(app(wrapperType="track", kind="song")), "result not an object": answer("x"),
                   "too large": (200, b" " * (store_lookup.MAX_BYTES + 1)), "missing count": (200, b'{"results": []}')}
        for name, reply in replies.items():
            with self.subTest(name):
                report = self.report(reply)
                self.assertEqual("unexpected", report["state"])
                self.assertNotIn("version", report)
                self.assertIn("想定した形式ではありません", report["warnings"][0])

    def test_a_release_date_in_an_odd_shape_is_dropped_not_passed_on(self):
        self.assertIsNone(self.report(answer(app(currentVersionReleaseDate="<script>")))["released"])
        self.assertIsNone(self.report(answer(app(currentVersionReleaseDate=None)))["released"])

    def test_names_descriptions_and_addresses_in_the_answer_are_not_returned(self):
        text = json.dumps(self.report(answer(app(version="1.3.0")), bundle="com.example.other"), ensure_ascii=False)
        for private in ("Example App", "Example Inc.", "A long description.", "https://example.com/", "apps.example.com", ID):
            self.assertNotIn(private, text)

    def test_input_that_is_not_an_id_or_a_country_is_refused_before_any_request(self):
        recorder = Recorder()
        for store_id in ("https://apps.example.com/jp/app/x/id123456789", "id123456789", "Example App", "", "12 34", "１２３"):
            with self.assertRaisesRegex(ValueError, "数字のアプリID"):
                check(store_id, "jp", fetch=recorder)
        for country in ("japan", "j", "", "j1", "jp&id=1"):
            with self.assertRaisesRegex(ValueError, "国コード"):
                check(ID, country, fetch=recorder)
        with self.assertRaisesRegex(ValueError, "数字とドット"):
            check(ID, "jp", "v1.2", fetch=recorder)
        self.assertEqual([], recorder.urls)

    def test_a_refused_value_is_not_repeated_in_the_error(self):
        with self.assertRaises(ValueError) as caught:
            check("https://apps.example.com/jp/app/secret-name/id1", "jp", fetch=Recorder())
        self.assertNotIn("secret-name", str(caught.exception))


class FactsTests(unittest.TestCase):
    def entries(self):
        return json.loads(store_lookup.DATA.read_text(encoding="utf-8"))["lookup_facts"]

    def test_the_data_states_only_what_apples_page_states(self):
        for entry in self.entries():
            self.assertTrue(entry["source_url"].startswith("https://developer.apple.com/"), entry["id"])
            if entry["status"] == "verified":
                self.assertTrue(entry["verified_on"] and entry["source_note"] and entry["fact"], entry["id"])
            else:
                self.assertFalse(set(entry) & {"fact", "endpoint", "verified_on"}, entry["id"])
        states = {entry["id"]: entry["status"] for entry in self.entries()}
        self.assertEqual(("verified", "unverified", "unverified"),
                         (states["APPLE-LOOKUP-BY-ID"], states["APPLE-LOOKUP-COUNTRY"], states["APPLE-LOOKUP-APP-FIELDS"]))

    def test_the_address_in_the_code_is_the_one_in_the_data(self):
        self.assertTrue(endpoint()[0].startswith("https://developer.apple.com/"))
        self.assertFalse(endpoint()[2])
        asked = next(entry for entry in self.entries() if entry["id"] == store_lookup.ENDPOINT_FACT)
        self.assertEqual(store_lookup.ENDPOINT, asked["endpoint"])

    def facts(self, change, today=date(2026, 12, 9)):
        entries = self.entries()
        change(next(entry for entry in entries if entry["id"] == "APPLE-LOOKUP-BY-ID"))
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "facts.json"
            path.write_text(json.dumps({"lookup_facts": entries}), encoding="utf-8")
            recorder = Recorder()
            return check(ID, "jp", "1.2.0", fetch=recorder, today=today, path=path), recorder.urls

    def test_without_a_verified_address_nothing_is_asked(self):
        for change in (lambda e: e.update(status="unverified"), lambda e: e.update(endpoint="https://lookup.example.com/"),
                       lambda e: e.update(verified_on="2027-01-01"), lambda e: e.update(id="OTHER"), lambda e: e.pop("verified_on")):
            report, urls = self.facts(change)
            self.assertEqual(("unverified", []), (report["state"], urls))
            self.assertIn("問い合わせていません", report["warnings"][0])
        with tempfile.TemporaryDirectory() as root:
            recorder = Recorder()
            self.assertEqual("unverified", check(ID, "jp", fetch=recorder, path=Path(root) / "missing.json")["state"])
            self.assertEqual([], recorder.urls)

    def test_a_read_older_than_180_days_still_asks_and_says_so(self):
        report, urls = self.facts(lambda e: None, date(2027, 6, 8))
        self.assertEqual(("found", 1), (report["state"], len(urls)))
        self.assertTrue(any("再確認" in note for note in report["notes"]))
        self.assertFalse(any("再確認" in note for note in self.facts(lambda e: None, date(2027, 6, 7))[0]["notes"]))


class CommandTests(unittest.TestCase):
    def run_command(self, recorder, **options):
        arguments = {"command": "published-check", "store_id": ID, "country": "jp", "published_version": "1.2.0",
                     "bundle": "com.example.app", **options}
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            with database(folder) as db, patch("store_lookup.fetch", recorder):
                tables = [name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
                count = lambda: {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in tables}
                before = count()
                result = execute(folder, db, argparse.Namespace(**arguments))
                self.assertEqual(before, count())
            self.assertFalse([path for path in folder.rglob("*") if path.is_file() and ID in path.read_text(errors="ignore")])
        return result["published_check"]

    def test_the_command_reports_and_saves_nothing(self):
        recorder = Recorder(answer(app(version="1.3.0")))
        report = self.run_command(recorder)
        self.assertEqual(("found", False, 1), (report["state"], report["version_match"], len(recorder.urls)))

    def test_the_command_refuses_bad_input_without_a_request(self):
        recorder = Recorder()
        with self.assertRaises(ValueError):
            self.run_command(recorder, store_id="Example App")
        self.assertEqual([], recorder.urls)


if __name__ == "__main__":
    unittest.main()
