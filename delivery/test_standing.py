"""The standing approval: off by default, bound to its terms, and refused whenever anything cannot be confirmed."""
import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import launchtower
import standing
from launchtower import database, dispatch_store, execute, save_config, save_operation, standing_approval

TARGET = {"platform": "ios", "bundle": "org.example.app", "store_id": "12", "locales": ["ja"]}
PRICES = {"base_territory": "JPN", "prices": [{"territory": "JPN", "currency": "JPY", "price": "0", "start": None, "end": None}]}


class Store:
    def __init__(self):
        self.remote = {"app": "12", "build": "1", "version_id": "v", "state": "READY_FOR_REVIEW"}
        self.live = {"store_territories": ["JPN"], "store_price_schedule": PRICES}
        self.sent = []

    def status(self, release):
        return dict(self.remote)

    def describe(self, action, release, remote):
        return {"effect": action, **self.live}

    def apply(self, action, remote, operation):
        self.sent.append(action)
        self.remote["state"] = "WAITING_FOR_REVIEW"

    def reconciled(self, action, before, remote, release, operation):
        return remote["state"] == "WAITING_FOR_REVIEW"


class StandingApprovalTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        opened = database(self.folder)
        self.db = opened.__enter__()
        self.addCleanup(opened.__exit__, None, None, None)
        self.release = {"id": "sample/ios/1.0/1/production", "app": "sample", "platform": "ios", "track": "production",
                        "version": "1.0", "build": "1", "price": "free", "regions": ["JP"], "purchases": False, "publication": "manual"}
        save_config(self.db, "releases", self.release)
        self.checks = [{"name": "source", "state": "pass"}, {"name": "publication", "state": "pending"},
                       {"name": "testers", "state": "pending", "category": "decision"}]
        self.store = Store()
        self.keys = {"metadata": "m"}
        self.drafted()
        # The packet is built from files; what it contains has its own tests.
        packet = patch("launchtower.review_sections", return_value=[])
        packet.start()
        self.addCleanup(packet.stop)

    def drafted(self, **data):
        save_operation(self.db, self.release, "listing-draft",
                       launchtower.listing_draft_digest(TARGET, self.keys, []), "verified", data)

    def grant(self, release=None):
        shown = standing_approval(self.db, TARGET, release or self.release)
        return standing_approval(self.db, TARGET, release or self.release, grant=shown["confirmation"])

    def submit(self, action="submit", **changed):
        state = {key: "x" for key in ("app", "platform", "bundle", "store_id", "version", "build", "track", "console")}
        state.update(checks=self.checks, images=[])
        return dispatch_store(self.db, {**self.release, **changed}, action, self.store, state, self.keys, target=TARGET, use_approval=True)

    def refused(self, word, **changed):
        result = self.submit(**changed)
        self.assertEqual("confirmation_required", result["state"])
        self.assertIn(word, " ".join(result["standing_refused"]))
        self.assertEqual([], self.store.sent)

    def test_nothing_is_sent_until_the_owner_grants_it_and_after_it_is_revoked(self):
        self.assertEqual("off", standing_approval(self.db, TARGET, self.release)["state"])
        self.assertEqual("confirmation_required", self.submit()["state"])
        with self.assertRaisesRegex(ValueError, "一致しません"):
            standing_approval(self.db, TARGET, self.release, grant="guess")
        self.assertEqual("on", self.grant()["state"])
        self.assertEqual("revoked", standing_approval(self.db, TARGET, self.release, revoke=True)["state"])
        self.assertEqual("confirmation_required", self.submit()["state"])
        self.assertEqual([], self.store.sent)

    def test_a_covered_version_is_sent_once_and_recorded_apart_from_the_owners_own_approvals(self):
        self.grant()
        result = self.submit()
        self.assertEqual(("received", "standing_approval"), (result["state"], result["authorized_by"]))
        self.submit()
        self.assertEqual(["submit"], self.store.sent)
        actions = {row["action"] for row in self.db.execute("SELECT action FROM operations")}
        self.assertIn("standing-submit", actions)
        self.assertNotIn("authorization-submit", actions)

    def test_a_later_version_with_the_same_terms_is_covered(self):
        self.grant()
        later = {**self.release, "id": "sample/ios/1.1/2/production", "version": "1.1", "build": "2"}
        self.assertEqual("on", standing_approval(self.db, TARGET, later)["state"])

    def test_it_never_publishes(self):
        self.grant()
        self.assertEqual("confirmation_required", self.submit("publish")["state"])
        automatic = {**self.release, "publication": "automatic"}
        self.assertIn("手動", standing_approval(self.db, TARGET, automatic)["problem"])
        with self.assertRaisesRegex(ValueError, "手動"):
            standing_approval(self.db, TARGET, automatic, grant="x")
        self.refused("公開方式", publication="automatic")

    def test_google_play_cannot_be_granted(self):
        self.assertIn("App Store", standing.cannot_grant(TARGET, {**self.release, "platform": "android"}))

    def test_changed_terms_void_it(self):
        self.grant()
        for changed, word in (({"price": "JPY 500"}, "価格"), ({"regions": ["JP", "US"]}, "配信地域"), ({"purchases": True}, "課金")):
            with self.subTest(word):
                self.assertEqual("void", standing_approval(self.db, TARGET, {**self.release, **changed})["state"])
                self.refused(word, **changed)

    def test_any_open_check_stops_it_even_one_that_does_not_gate(self):
        self.grant()
        self.checks.append({"name": "audit_x", "state": "pending", "category": "unverified_risk"})
        self.refused("audit_x")

    def test_the_live_store_must_match_the_terms(self):
        self.grant()
        self.store.live = {"store_territories": ["JPN", "USA"], "store_price_schedule": PRICES}
        self.refused("配信地域")
        self.store.live = {"store_territories": ["JPN"], "store_price_schedule": {
            "base_territory": "JPN", "prices": [{"territory": "JPN", "currency": "JPY", "price": "100", "start": None, "end": None}]}}
        self.refused("価格")
        self.store.live = {}
        self.refused("読み戻せていません")

    def test_worldwide_checks_the_excluded_countries(self):
        release = {"region_scope": "worldwide", "region_excludes": ["CN"], "price": "JPY 500"}
        prices = {"base_territory": "JPN", "prices": [{"territory": "JPN", "currency": "JPY", "price": "500.0"},
                                                      {"territory": "USA", "currency": "USD", "price": "3.99"}]}
        live = {"store_territories": ["JPN", "USA"], "store_price_schedule": prices}
        self.assertIsNone(standing.store_mismatch(release, live))
        self.assertIn("除外", standing.store_mismatch(release, {**live, "store_territories": ["CHN", "JPN"]}))
        self.assertIn("対応づけ", standing.store_mismatch({**release, "region_excludes": ["XX"]}, live))

    def test_an_unfinished_draft_or_a_rejected_version_needs_the_owner(self):
        self.grant()
        self.drafted(required=["review_contact"])
        self.refused("review_contact")
        self.drafted()
        self.store.remote["state"] = "REJECTED"
        self.refused("差し戻された")

    def test_the_command_grants_only_the_text_it_showed_and_deleting_the_app_forgets_it(self):
        save_config(self.db, "profiles", {"id": "sample", "name": "Sample", "repo": str(self.folder), "targets": {"ios": TARGET}})
        def call(*options):
            args = launchtower.build_parser().parse_args(["standing-approval", self.release["id"], *options])
            return execute(self.folder, self.db, args)["standing_approval"]
        shown = call()
        self.assertTrue(any("読まないまま" in line for line in shown["statement"]))
        self.assertEqual("on", call("--grant", shown["confirmation"])["state"])
        execute(self.folder, self.db, argparse.Namespace(command="archive", id=self.release["id"], app=None, restore=False,
                                                         delete=True, confirm_delete=self.release["id"]))
        self.assertIsNone(launchtower.saved_setting(self.db, standing.setting_id(self.release)))


if __name__ == "__main__":
    unittest.main()
