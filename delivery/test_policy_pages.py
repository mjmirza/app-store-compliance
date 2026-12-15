import argparse
import json
import os
import re
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import policy_pages
from intake import CODE_LISTS
from policy_pages import ANSWERS_FILE, choose, draft, forbidden_hits, load, read_answers, state_from
from launchtower import database, execute

EMAIL = "support-example@example.com"
TODAY = date(2026, 12, 9)
DATA = load()


def values(**over):
    base = {"ads": "no", "data": "local", "account_creation": "no", "age": "general", "purchases": "no"}
    base.update(over)
    return {key: value for key, value in base.items() if value is not None}


def sent(**over):
    """A transmitting app: usage data, no ads, no account, no purchases."""
    return values(**{"data": "transmitted", "data_types": "usage", "tracking": "no", **over})


def ids(declared, answers=None):
    state = state_from(declared, answers or {}, EMAIL, DATA["data_type_labels"])
    state["app"] = "Sample App"
    return {item["id"] for item in choose(state, DATA)}


def text_of(markup):
    """What a reader sees: the markup, the style and the attributes are not text."""
    markup = re.sub(r"<style>.*?</style>", " ", markup, flags=re.S)
    return re.sub(r"<[^>]+>", " ", markup)


class Tree(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.playbook = self.root / "playbook"
        self.playbook.mkdir()
        self.repo = self.root / "app"
        (self.repo / ANSWERS_FILE.parent).mkdir(parents=True)
        self.out = self.root / "pages"
        self.target = {"default_language": "ja", "locales": ["ja", "en-US"]}

    def answers(self, **content):
        (self.repo / ANSWERS_FILE).write_text(json.dumps(content), encoding="utf-8")

    def draft(self, answers=None, environ=None, **kwargs):
        defaults = dict(app="Sample App", values=answers or values(), target=self.target, repo=self.repo, out=self.out,
                        workspace=self.workspace, root=self.playbook, environ={policy_pages.ENV_EMAIL: EMAIL} if environ is None else environ,
                        today=TODAY)
        return draft(**{**defaults, **kwargs})

    def pages(self, out=None):
        base = Path(out or self.out)
        return {path.relative_to(base).as_posix(): path.read_text(encoding="utf-8") for path in sorted(base.rglob("*")) if path.is_file()}


class DataTests(unittest.TestCase):
    def test_no_fixed_text_holds_a_forbidden_word(self):
        for item in DATA["sentences"]:
            for lang in ("ja", "en"):
                self.assertEqual([], forbidden_hits(item[lang], lang, DATA), item["id"])
        for name, texts in DATA["ui"].items():
            for lang in ("ja", "en"):
                self.assertEqual([], forbidden_hits(texts[lang], lang, DATA), name)
        for table in ("data_type_labels", "purpose_labels"):
            for code, texts in DATA[table].items():
                for lang in ("ja", "en"):
                    self.assertEqual([], forbidden_hits(texts[lang], lang, DATA), code)
        for section in DATA["sections"]:
            for lang in ("ja", "en"):
                self.assertEqual([], forbidden_hits(section["heading"][lang], lang, DATA), section["id"])

    def test_the_forbidden_words_are_matched_as_words_in_english_and_as_written_in_japanese(self):
        self.assertEqual(["のみ"], forbidden_hits("端末内のみ保存します", "ja", DATA))
        self.assertEqual(["決して"], forbidden_hits("決して共有しません", "ja", DATA))
        self.assertIn("never", forbidden_hits("We never share it.", "en", DATA))
        self.assertIn("all", forbidden_hits("Covers all data.", "en", DATA))
        self.assertEqual([], forbidden_hits("Android small installs", "en", DATA))

    def test_every_sentence_has_both_languages_one_known_cause_and_known_placeholders(self):
        seen = set()
        sections = {item["id"] for item in DATA["sections"]}
        for item in DATA["sentences"]:
            self.assertNotIn(item["id"], seen)
            seen.add(item["id"])
            self.assertRegex(item["cause"], policy_pages.CAUSE, item["id"])
            self.assertIn(item["section"], sections, item["id"])
            self.assertIn(item["kind"], {"p", "li"}, item["id"])
            for lang in ("ja", "en"):
                self.assertTrue(item[lang].strip(), item["id"])
                self.assertLessEqual(set(re.findall(r"\{(\w+)\}", item[lang])),
                                     {"app", "developer", "date", "email", "label", "service", "deletion_days"}, item["id"])
            self.assertEqual(sorted(re.findall(r"\{(\w+)\}", item["ja"])), sorted(re.findall(r"\{(\w+)\}", item["en"])), item["id"])

    def test_every_data_type_the_declarations_can_name_has_a_label_in_both_languages(self):
        self.assertEqual(set(CODE_LISTS["data_types"]), set(DATA["data_type_labels"]))
        for texts in [*DATA["data_type_labels"].values(), *DATA["purpose_labels"].values()]:
            self.assertTrue(texts["ja"] and texts["en"])

    def test_the_store_requirements_name_the_operators_page_and_the_day(self):
        self.assertEqual({"apple", "google"}, {item["store"] for item in DATA["requirements"]})
        for item in DATA["requirements"]:
            self.assertEqual("verified", item["status"])
            self.assertTrue(item["source_url"].startswith("https://") and item["verified_on"] and item["source_note"])

    def test_no_sentence_cites_a_law(self):
        for item in DATA["sentences"]:
            for lang in ("ja", "en"):
                self.assertNotRegex(item[lang], r"GDPR|CCPA|COPPA|個人情報保護法|法律|law", item["id"])


class SelectionTests(unittest.TestCase):
    def test_an_app_that_collects_nothing(self):
        self.assertEqual({"about.base", "about.date", "collected.local", "collected.none", "ads.no", "account.no",
                          "features.purchases.no", "children.general", "contact.privacy", "support.lead", "support.contact"},
                         ids(values()))

    def test_user_directed_traffic_is_not_called_device_only(self):
        found = ids(values(data="user_directed"))
        self.assertIn("collected.user_directed", found)
        self.assertIn("collected.none", found)
        self.assertNotIn("collected.local", found)
        self.assertNotIn("collected.lead", found)

    def test_an_unanswered_data_choice_is_never_read_as_device_only(self):
        with self.assertRaises(ValueError):
            state_from(values(data=None), {}, EMAIL, DATA["data_type_labels"])

    def test_user_directed_with_ads_contradicts(self):
        with self.assertRaises(ValueError):
            state_from(values(data="user_directed", ads="yes"), {}, EMAIL, DATA["data_type_labels"])

    def test_analytics_with_named_purposes_and_services(self):
        found = ids(sent(), answers={"purposes": ["analytics"], "services": ["Example Analytics"]})
        self.assertLessEqual({"collected.lead", "collected.type.usage", "purposes.lead", "purposes.item.analytics",
                              "services.lead", "services.item", "tracking.no"}, found)
        self.assertFalse({"collected.none", "collected.local"} & found)

    def test_ads_and_tracking(self):
        found = ids(values(data="transmitted", data_types="identifiers", ads="yes", tracking="yes"))
        self.assertLessEqual({"ads.yes", "tracking.yes"}, found)
        self.assertFalse({"ads.no", "tracking.no", "collected.none"} & found)

    def test_location_is_a_data_type_sentence(self):
        found = ids(sent(data_types="location,usage"))
        self.assertLessEqual({"collected.type.location", "collected.type.usage"}, found)

    def test_without_service_names_no_service_sentence_exists(self):
        self.assertFalse({"services.lead", "services.item"} & ids(sent()))

    def test_without_purposes_no_purpose_sentence_exists(self):
        self.assertFalse({key for key in ids(sent()) if key.startswith("purposes.")})

    def test_each_answer_changes_only_the_sentences_that_name_it(self):
        base = sent(ai=None, ugc=None)
        before = ids(base)
        cases = (({"ads": "yes"}, {"ads.no"}, {"ads.yes"}),
                 ({"age": "children"}, {"children.general"}, {"children.children"}),
                 ({"age": "adults"}, {"children.general"}, {"children.adults"}),
                 ({"purchases": "yes"}, {"features.purchases.no"}, {"features.purchases.yes"}),
                 ({"account_creation": "yes"}, {"account.no"}, {"account.yes"}),
                 ({"tracking": "yes"}, {"tracking.no"}, {"tracking.yes"}),
                 ({"ai": "yes"}, set(), {"features.ai"}),
                 ({"ugc": "yes"}, set(), {"features.ugc"}),
                 ({"data_types": "usage,location"}, set(), {"collected.type.location"}))
        for change, removed, added in cases:
            with self.subTest(change):
                after = ids({**base, **change})
                self.assertEqual((removed, added), (before - after, after - before))

    def test_a_promise_appears_only_with_its_own_answer(self):
        base = ids(sent())
        self.assertEqual({"about.developer", "support.developer"}, ids(sent(), answers={"developer": "Example Co."}) - base)
        self.assertEqual({"requests.lead"}, ids(sent(), answers={"accepts_requests": True}) - base)
        self.assertEqual({"requests.lead", "requests.days"},
                         ids(sent(), answers={"accepts_requests": True, "deletion_days": 30}) - base)
        # A period without the promise to accept requests says nothing at all.
        self.assertEqual(set(), ids(sent(), answers={"deletion_days": 30}) - base)

    def test_an_unanswered_question_is_never_taken_as_no(self):
        for key, label in (("ads", "広告"), ("account_creation", "アカウント"), ("age", "対象年齢"), ("purchases", "課金")):
            for value in (None, "", "pending"):
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, label):
                    state_from(values(**{key: value}), {}, EMAIL, DATA["data_type_labels"])
        with self.assertRaisesRegex(ValueError, "データの扱い"):
            state_from(values(data="pending"), {}, EMAIL, DATA["data_type_labels"])
        with self.assertRaisesRegex(ValueError, "データの種類"):
            state_from(values(data="transmitted", tracking="no"), {}, EMAIL, DATA["data_type_labels"])
        with self.assertRaisesRegex(ValueError, "トラッキング"):
            state_from(values(data="transmitted", data_types="usage"), {}, EMAIL, DATA["data_type_labels"])

    def test_answers_that_contradict_each_other_stop_the_draft(self):
        for key in ("ads", "account_creation", "ugc"):
            for data in ("local", "user_directed"):
                with self.subTest(key=key, data=data), self.assertRaisesRegex(ValueError, "食い違"):
                    state_from(values(**{key: "yes", "data": data}), {}, EMAIL, DATA["data_type_labels"])
        # Shared posts are fine when the data is declared as sent.
        self.assertEqual("yes", state_from(sent(ugc="yes"), {}, EMAIL, DATA["data_type_labels"])["answers"]["ugc"])

    def test_an_unknown_data_type_is_refused(self):
        with self.assertRaisesRegex(ValueError, "teleport"):
            state_from(sent(data_types="usage,teleport"), {}, EMAIL, DATA["data_type_labels"])

    def test_nothing_is_collected_only_when_every_related_answer_is_no(self):
        for change in ({"purchases": "yes"}, {"data": "transmitted", "data_types": "usage", "tracking": "no"}):
            self.assertNotIn("collected.none", ids(values(**change)))
        # Tracking is not asked when the data stays on the device, so an unanswered one does not hold the sentence back.
        self.assertIn("collected.none", ids(values()))


class DraftTests(Tree):
    def test_both_languages_with_the_base_language_at_the_root(self):
        result = self.draft()
        self.assertEqual(("draft", ["ja", "en"], "ja"), (result["state"], result["languages"], result["base_language"]))
        self.assertEqual({"index.html", "privacy/index.html", "support/index.html", "en/index.html",
                          "en/privacy/index.html", "en/support/index.html"}, set(self.pages()))
        pages = self.pages()
        self.assertIn('lang="ja"', pages["privacy/index.html"])
        self.assertIn('lang="en"', pages["en/privacy/index.html"])
        self.assertIn("個人データを収集していません", pages["privacy/index.html"])
        self.assertIn("does not collect personal data", pages["en/privacy/index.html"])
        self.assertEqual([item["path"] for item in result["files"]], sorted(self.pages()))

    def test_an_english_default_language_puts_english_at_the_root(self):
        self.target = {"default_language": "en-US", "locales": ["en-US", "ja"]}
        self.assertEqual(["en", "ja"], self.draft()["languages"])
        self.assertIn('lang="en"', self.pages()["privacy/index.html"])
        self.assertIn('lang="ja"', self.pages()["ja/privacy/index.html"])

    def test_a_japanese_only_listing_writes_one_language(self):
        self.target = {"default_language": "ja", "locales": ["ja"]}
        self.draft()
        self.assertEqual({"index.html", "privacy/index.html", "support/index.html"}, set(self.pages()))

    def test_another_language_is_left_out(self):
        self.target = {"default_language": "de-DE", "locales": ["de-DE", "fr-FR"]}
        self.assertEqual(["ja"], self.draft()["languages"])

    def test_a_draft_is_marked_and_an_approved_page_is_not(self):
        self.draft()
        for name, text in self.pages().items():
            self.assertIn("data-storegate-draft", text, name)
            self.assertIn('name="storegate-draft"', text, name)
        self.assertIn("法的助言ではありません", self.pages()["privacy/index.html"])
        self.assertIn("not legal advice", self.pages()["en/privacy/index.html"])
        approved = self.root / "approved"
        result = self.draft(out=approved, approved=True)
        self.assertEqual("approved", result["state"])
        for name, text in self.pages(approved).items():
            self.assertNotIn("storegate-draft", text, name)
            self.assertNotIn("法的助言", text, name)

    def test_the_same_answers_make_the_same_files(self):
        first = self.draft()
        second = self.draft(out=self.root / "again")
        self.assertEqual(first["files"], second["files"])
        self.assertEqual(self.pages(), self.pages(self.root / "again"))

    def test_the_result_gives_no_digest_of_pages_that_hold_the_address(self):
        # A digest of a page with the support address lets anyone check a guessed address against it.
        for item in self.draft()["files"]:
            self.assertEqual({"path", "bytes"}, set(item), item["path"])

    def test_every_relative_link_leads_to_a_page_that_was_written(self):
        self.draft()
        pages = self.pages()
        for name, text in pages.items():
            for href in re.findall(r'href="([^"]+)"', text):
                if href.startswith("mailto:"):
                    continue
                target = os.path.normpath(os.path.join(os.path.dirname(name), href)).replace("\\", "/")
                target = "index.html" if target == "." else target.rstrip("/") + "/index.html" if not target.endswith(".html") else target
                self.assertIn(target, pages, (name, href))

    def test_a_page_holds_no_script_and_no_outside_address(self):
        self.answers(services=["Example Analytics"], developer="Example Co.")
        self.draft(sent(), approved=True)
        for name, text in self.pages().items():
            self.assertNotRegex(text, r"<script|<link|<img|<iframe|src=|https?://", name)

    def test_what_the_person_wrote_goes_in_as_it_is_and_nothing_is_added(self):
        extra = self.repo / ANSWERS_FILE.parent / "extra.ja.txt"
        extra.write_text("お問い合わせの記録は、事務所で保管します。\n\n<script>x</script> & 2段落目", encoding="utf-8")
        self.draft()
        text = self.pages()["privacy/index.html"]
        self.assertIn("補足", text)
        self.assertIn("お問い合わせの記録は、事務所で保管します。", text)
        self.assertIn("&lt;script&gt;x&lt;/script&gt; &amp; 2段落目", text)
        self.assertNotIn("<script", text)
        self.assertNotIn("Additional information", self.pages()["en/privacy/index.html"])

    def test_a_forbidden_word_in_the_persons_own_text_is_flagged_not_changed(self):
        (self.repo / ANSWERS_FILE.parent / "extra.ja.txt").write_text("データは決して外に出しません。", encoding="utf-8")
        result = self.draft()
        self.assertIn("データは決して外に出しません。", self.pages()["privacy/index.html"])
        self.assertTrue(any("決して" in note for note in result["notes"]))

    def test_no_drawn_page_holds_a_forbidden_word(self):
        combos = (values(), sent(), values(data="transmitted", data_types="identifiers,location,health", ads="yes",
                                          tracking="yes", account_creation="yes", purchases="yes", age="children", ai="yes", ugc="yes"),
                  sent(age="adults"))
        for number, answers in enumerate(combos):
            self.answers(developer="Example Co.", services=["Example Service"], purposes=["analytics", "advertising"],
                         accepts_requests=True, deletion_days=30)
            result = self.draft(answers, out=self.root / f"out{number}", approved=bool(number % 2))
            for name, text in self.pages(self.root / f"out{number}").items():
                lang = "en" if name.startswith("en/") else "ja"
                plain = text_of(text).replace("Example Co.", "").replace("Example Service", "").replace(EMAIL, "")
                self.assertEqual([], forbidden_hits(plain, lang, DATA), (number, name))
            self.assertTrue(result["sentences"])

    def test_values_are_escaped_once(self):
        self.answers(developer="A & B Inc.", services=["Example Service"])
        self.draft(sent(), app="<b>Sample</b> & Co")
        text = self.pages()["privacy/index.html"]
        self.assertNotIn("<b>Sample", text)
        self.assertIn("&lt;b&gt;Sample&lt;/b&gt; &amp; Co", text)
        self.assertNotIn("&amp;amp;", text)
        self.assertIn("A &amp; B Inc.", text)
        self.assertIn("<title>&lt;b&gt;Sample&lt;/b&gt; &amp; Co プライバシーポリシー</title>", text)

    def test_the_gaps_say_what_the_answers_leave_out(self):
        result = self.draft(sent(account_creation="yes", age="children"))
        joined = "\n".join(result["gaps"])
        for word in ("利用目的", "サービス", "提供者", "削除を依頼できるWebページ", "Families"):
            self.assertIn(word, joined)
        # An app that sends nothing and promises nothing has only the unnamed provider left to mention.
        quiet = self.draft(values(), out=self.root / "quiet")["gaps"]
        self.assertEqual(1, len(quiet))
        self.assertIn("提供者", quiet[0])

    def test_a_personal_public_contact_is_warned_about(self):
        self.target = {**self.target, "contact_public": "personal"}
        self.assertTrue(any("個人のアドレス" in gap for gap in self.draft()["gaps"]))

    def test_the_result_names_what_each_store_page_says(self):
        result = self.draft()
        self.assertEqual({"apple", "google"}, {item["store"] for item in result["requirements"]})
        self.assertTrue(all(item["source_url"].startswith("https://") for item in result["requirements"]))

    def test_nothing_touches_the_network(self):
        with patch("socket.socket.connect", side_effect=AssertionError("network used")), \
             patch("socket.create_connection", side_effect=AssertionError("network used")):
            self.draft()


class EmailTests(Tree):
    def test_the_address_is_in_the_pages_and_nowhere_else(self):
        result = self.draft()
        pages = self.pages()
        self.assertEqual({"privacy/index.html", "support/index.html", "en/privacy/index.html", "en/support/index.html"},
                         {name for name, text in pages.items() if EMAIL in text})
        self.assertIn(f'href="mailto:{EMAIL}"', pages["support/index.html"])
        self.assertNotIn(EMAIL, json.dumps(result, ensure_ascii=False))
        self.assertEqual("included", result["contact"])
        for path in self.root.rglob("*"):
            if path.is_file() and self.out not in path.parents:
                self.assertNotIn(EMAIL.encode(), path.read_bytes(), path)

    def test_the_address_is_not_read_from_the_answers_file(self):
        for key in ("email", "contact_email"):
            self.answers(**{key: EMAIL})
            with self.assertRaisesRegex(ValueError, "使えるのは") as caught:
                self.draft()
            self.assertNotIn(EMAIL, str(caught.exception))
        self.answers(developer=f"Example Co. <{EMAIL}>")
        with self.assertRaises(ValueError) as caught:
            self.draft()
        self.assertNotIn(EMAIL, str(caught.exception))

    def test_a_missing_or_malformed_address_stops_the_draft_without_repeating_it(self):
        with self.assertRaisesRegex(ValueError, policy_pages.ENV_EMAIL):
            self.draft(environ={})
        for bad in ("not-an-address", "op://vault/item/email", "a@example.com, b@example.com", "<a@example.com>",
                    "a@example", "x" * 250 + "@example.com"):
            with self.subTest(bad[:20]), self.assertRaises(ValueError) as caught:
                self.draft(environ={policy_pages.ENV_EMAIL: bad})
            self.assertNotIn(bad, str(caught.exception))
            self.assertFalse(self.out.exists())

    def test_the_address_cannot_be_passed_as_an_argument(self):
        self.assertFalse([name for name in policy_pages.draft.__code__.co_varnames[:policy_pages.draft.__code__.co_argcount]
                          if "email" in name or "contact" in name])


class OutputFolderTests(Tree):
    def test_the_folder_must_be_new_or_empty_and_outside_the_workspace_and_the_playbook(self):
        for bad in (self.workspace, self.workspace / "pages", self.playbook / "pages"):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, "外のフォルダ"):
                self.draft(out=bad)
        # On a case-insensitive volume another spelling of the same folder is the same folder.
        upper = Path(str(self.workspace.resolve()).upper())
        if upper.exists() and str(upper) != str(self.workspace.resolve()):
            with self.assertRaisesRegex(ValueError, "外のフォルダ"):
                self.draft(out=upper / "pages")
        full = self.root / "full"
        full.mkdir()
        (full / "keep.txt").write_text("mine")
        with self.assertRaisesRegex(ValueError, "上書きしません"):
            self.draft(out=full)
        self.assertEqual("mine", (full / "keep.txt").read_text())
        empty = self.root / "empty"
        empty.mkdir()
        self.assertEqual("draft", self.draft(out=empty)["state"])
        with self.assertRaisesRegex(ValueError, "親フォルダ"):
            self.draft(out=self.root / "missing" / "pages")
        (self.root / "file").write_text("x")
        with self.assertRaisesRegex(ValueError, "新しいフォルダ"):
            self.draft(out=self.root / "file")

    def test_a_link_is_refused(self):
        link = self.root / "link"
        link.symlink_to(self.root / "elsewhere", target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "リンク"):
            self.draft(out=link)

    def test_a_failed_write_leaves_nothing_behind(self):
        real = Path.write_text
        calls = []

        def fail(path, *args, **kwargs):
            calls.append(path)
            if len(calls) == 3:
                raise OSError("disk")
            return real(path, *args, **kwargs)
        with patch.object(Path, "write_text", fail), self.assertRaisesRegex(ValueError, "書き出せません"):
            self.draft()
        self.assertEqual([], [path for path in self.out.rglob("*") if path.is_file()])

    def test_a_refused_draft_writes_nothing(self):
        with self.assertRaises(ValueError):
            self.draft(values(ads="pending"))
        self.assertFalse(self.out.exists())


class AnswersFileTests(Tree):
    def test_a_missing_file_means_no_answers(self):
        self.assertEqual({}, read_answers(self.repo))

    def test_the_choices_of_each_answer_are_checked(self):
        for bad in ({"purposes": "analytics"}, {"services": "Example"}, {"services": [""]}, {"services": ["x" * 61]},
                    {"accepts_requests": "yes"}, {"deletion_days": 0}, {"deletion_days": 366}, {"deletion_days": "30"},
                    {"deletion_days": True}, {"developer": ""}, {"developer": 3}, {"developer": "line\nbreak"},
                    {"services": ["<img>"]}, {"unknown": 1}):
            with self.subTest(bad):
                self.answers(**bad)
                with self.assertRaises(ValueError):
                    read_answers(self.repo)

    def test_a_purpose_that_is_not_listed_is_refused(self):
        self.answers(purposes=["selling"])
        with self.assertRaisesRegex(ValueError, "selling"):
            self.draft()

    def test_services_are_listed_once_each(self):
        self.answers(services=["Example", "example", "Other"])
        self.assertEqual(["Example", "Other"], read_answers(self.repo)["services"])

    def test_a_file_that_is_not_json_is_refused(self):
        (self.repo / ANSWERS_FILE).write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "JSON"):
            read_answers(self.repo)


class CommandTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.folder = self.root / "workspace"
        self.repo = self.root / "repo"
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.org",
                        "commit", "-qm", "fixture", "--allow-empty"], check=True)
        profile = self.root / "profile.json"
        profile.write_text(json.dumps({"id": "fixture", "name": "Synthetic Fixture", "repo": str(self.repo), "targets": {
            "ios": {"bundle": "org.example.fixture", "store_id": "123", "provider": "fixture", "build_method": "xcode",
                    "export_path": "exports", "preflight": ["fixture-check"], "default_language": "ja", "locales": ["ja", "en-US"]}}}))
        self.call("register", file=profile)
        inventory = patch("launchtower.device_inventory", return_value=None)
        inventory.start()
        self.addCleanup(inventory.stop)
        release = self.root / "release.json"
        release.write_text(json.dumps({"app": "fixture", "platform": "ios", "version": "1.0.12", "build": "108", "regions": ["JP"],
                                       "price": "free", "publication": "manual", "purchases": False, "first": True}))
        self.release_id = self.call("release", file=release)["id"]

    def call(self, command, **kwargs):
        defaults = {"id": getattr(self, "release_id", None)}
        with database(self.folder) as db:
            return execute(self.folder, db, argparse.Namespace(command=command, **(defaults | kwargs)))

    def save(self, answers):
        with patch("launchtower.audit_source"), patch("launchtower.audit_build_preflight"), patch("launchtower.store_readback"):
            self.call("intake", answers_json=json.dumps(answers), revision=None)

    def pages_draft(self, **kwargs):
        with patch.dict(os.environ, {policy_pages.ENV_EMAIL: EMAIL}):
            return self.call("pages-draft", out=str(self.root / "pages"), approved=False, **kwargs)

    def test_unanswered_declarations_stop_the_draft_and_name_what_is_missing(self):
        with self.assertRaisesRegex(ValueError, "広告") as caught:
            self.pages_draft()
        self.assertIn("対象年齢", str(caught.exception))
        self.assertFalse((self.root / "pages").exists())

    def test_the_saved_declarations_become_the_pages_and_nothing_else_is_saved(self):
        self.save({"ads": "no", "data": "local", "account_creation": "no", "age": "general"})
        counts = {}
        with database(self.folder) as db:
            for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                counts[name] = db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
        result = self.pages_draft()["pages_draft"]
        self.assertEqual(("draft", ["ja", "en"]), (result["state"], result["languages"]))
        text = (self.root / "pages" / "privacy" / "index.html").read_text(encoding="utf-8")
        self.assertIn("Synthetic Fixture", text)
        self.assertIn("個人データを収集していません", text)
        self.assertIn("アプリ内の購入はありません", text)
        with database(self.folder) as db:
            after = {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in counts}
        self.assertEqual(counts, after)
        for path in [*self.folder.rglob("*"), *self.repo.rglob("*")]:
            if path.is_file() and ".git" not in path.parts:
                self.assertNotIn(EMAIL.encode(), path.read_bytes(), path)
        self.assertNotIn(EMAIL, json.dumps(result, ensure_ascii=False))

    def test_the_answers_file_in_the_app_folder_adds_the_named_services(self):
        self.save({"ads": "no", "data": "transmitted", "data_types": "usage", "tracking": "no", "account_creation": "no",
                   "age": "general"})
        (self.repo / ANSWERS_FILE.parent).mkdir(parents=True)
        (self.repo / ANSWERS_FILE).write_text(json.dumps({"services": ["Example Analytics"], "purposes": ["analytics"]}))
        result = self.pages_draft()["pages_draft"]
        self.assertIn("services.item", result["sentences"])
        self.assertIn("Example Analytics", (self.root / "pages" / "privacy" / "index.html").read_text(encoding="utf-8"))
        self.assertNotIn(EMAIL, json.dumps(result, ensure_ascii=False))

    def test_a_test_release_uses_the_apps_production_answer_about_purchases(self):
        # A test release is not asked about purchases; the policy covers the app, so the production answer is used.
        declared = {"ads": "no", "data": "local", "account_creation": "no", "age": "general"}
        profile = self.root / "profile-android.json"
        profile.write_text(json.dumps({"id": "fixture-android", "name": "Synthetic Fixture", "repo": str(self.repo), "targets": {
            "android": {"bundle": "org.example.fixture", "store_id": "org.example.fixture", "build_method": "gradle",
                        "default_language": "ja", "locales": ["ja-JP"], "declarations": declared}}}))
        self.call("register", file=profile)
        ids = {}
        for track, extra in (("production", {"price": "free", "publication": "manual", "purchases": False, "first": True,
                                             "regions": ["JP"]}), ("closed", {"regions": ["JP"]})):
            source = self.root / f"release-{track}.json"
            source.write_text(json.dumps({"app": "fixture-android", "platform": "android", "version": "1.0.0", "build": "3",
                                          "track": track, **extra}))
            ids[track] = self.call("release", file=source)["id"]
        result = self.pages_draft(id=ids["closed"])["pages_draft"]
        self.assertEqual("draft", result["state"])
        self.assertIn("アプリ内の購入はありません", (self.root / "pages" / "privacy" / "index.html").read_text(encoding="utf-8"))

    def test_the_output_inside_the_workspace_is_refused(self):
        self.save({"ads": "no", "data": "local", "account_creation": "no", "age": "general"})
        with patch.dict(os.environ, {policy_pages.ENV_EMAIL: EMAIL}), self.assertRaisesRegex(ValueError, "外のフォルダ"):
            self.call("pages-draft", out=str(self.folder / "pages"), approved=False)


if __name__ == "__main__":
    unittest.main()
