"""How launchtower.py is wired, so that a call starts fast without changing what it accepts.

The command line names some choices as literals and imports most modules on first use, so a call does not import every
module. These tests keep the literals equal to the constants they stand for, keep each deferred name importable, and keep
the modules a plain call does not need out of it."""
import argparse
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import launchtower

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent


def subcommand(parser, path):
    for name in path.split():
        parser = next(action for action in parser._actions
                      if isinstance(action, argparse._SubParsersAction)).choices[name]
    return parser


def choices(parser, command, option):
    for action in subcommand(parser, command)._actions:
        if option in action.option_strings:
            return list(action.choices)
    raise KeyError(option)


class ChoiceLiteralTests(unittest.TestCase):
    """Each literal list of choices equals the module constant it was written from, in the same order (the order is
    what `--help` and the error message show)."""

    def setUp(self):
        self.parser = launchtower.build_parser()

    def test_choices_follow_their_modules(self):
        import app_preview
        import device_import
        import pages
        import play_account
        import update
        expected = {
            ("update-record", "--outcome"): list(update.OUTCOMES),
            ("preview-check", "--kind"): list(app_preview.KINDS),
            ("device-capture import", "--slot"): list(device_import.APPLE_SLOTS + device_import.PLAY_SLOTS),
            ("pages-connect", "--method"): sorted(pages.CONNECT_KEYS),
            ("play-account", "--set"): sorted(play_account.KIND_KEYS),
        }
        for (command, option), values in expected.items():
            with self.subTest(command=command, option=option):
                self.assertEqual(choices(self.parser, command, option), values)

    def test_every_command_prints_its_help(self):
        """A help text with a bare % stops `--help` for that command with a traceback."""
        def walk(parser, name):
            with self.subTest(command=name or "(top)"):
                self.assertTrue(parser.format_help())
            for action in parser._actions:
                if isinstance(action, argparse._SubParsersAction):
                    for child, sub in action.choices.items():
                        walk(sub, f"{name} {child}".strip())
        walk(self.parser, "")

    def test_update_build_methods_follow_start(self):
        import start
        self.assertEqual(choices(self.parser, "update", "--method"), [key for key, _ in start.METHODS])

    def test_review_contact_variables_follow_stores(self):
        import preflight
        import stores
        self.assertEqual(preflight._REVIEW_CONTACT_ENV_KEYS, tuple(stores.REVIEW_CONTACT_ENV.values()))


class DeferredImportTests(unittest.TestCase):
    def test_every_deferred_module_can_be_imported(self):
        deferred = {name: value for name, value in vars(launchtower).items() if isinstance(value, launchtower._LazyModule)}
        self.assertGreater(len(deferred), 10)
        for name, module in deferred.items():
            with self.subTest(name=name):
                self.assertTrue(module._load().__name__)

    def test_every_deferred_function_reaches_its_module(self):
        import idrules
        import jdk
        import leadtimes
        import suggest
        for name, module in (("bundle_problem", idrules), ("resolve_jdk", jdk), ("lead_times", leadtimes),
                             ("suggestions", suggest)):
            with self.subTest(name=name):
                self.assertTrue(callable(getattr(module, name)))
                self.assertIn(f"from {module.__name__} import {name} as _fn",
                              Path(launchtower.__file__).read_text(encoding="utf-8"))

    def test_setting_an_attribute_reaches_the_module(self):
        import update
        original = update.OUTCOMES
        try:
            launchtower.updating.OUTCOMES = ("changed",)
            self.assertEqual(update.OUTCOMES, ("changed",))
        finally:
            update.OUTCOMES = original
        self.assertIn("OUTCOMES", dir(launchtower.updating))
        self.assertEqual(repr(launchtower.updating), "<lazy module 'update'>")

    def test_deferred_readback_names_resolve(self):
        import readback
        import stores
        self.assertIs(readback.StoreError, stores.StoreError)
        self.assertIs(readback.Google, stores.Google)
        with self.assertRaises(AttributeError):
            readback.no_such_name  # noqa: B018

    def test_a_plain_call_does_not_import_the_store_clients(self):
        program = (
            f"import sys; sys.path.insert(0, {str(ROOT)!r}); sys.argv = ['launchtower.py', '--help']\n"
            "import launchtower, json\n"
            "print(json.dumps(sorted(m for m in sys.modules if m in "
            "('stores', 'apple_results', 'start', 'update', 'pages', 'device_capture', 'android_capture'))))\n"
        )
        result = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, timeout=60, check=True)
        self.assertEqual(json.loads(result.stdout), [])


class BundleContentsTests(unittest.TestCase):
    """Launch Tower runs the engine from the files desktop/build.sh copies into the app. A file the engine or the guard
    reads that is not copied makes every release in the app unreadable, and only a built app shows it."""

    def setUp(self):
        script = (REPO / "desktop" / "build.sh").read_text(encoding="utf-8")
        listed = re.search(r'"\$repo/delivery/"\{([^}]*)\}\.py', script)
        self.assertIsNotNone(listed, "desktop/build.sh no longer lists the delivery modules in one brace list")
        self.modules = set(listed.group(1).split(","))
        self.bundled = set(re.findall(r'\$repo/((?:scripts|data|agent-os/hooks)/[\w./-]+)', script))

    def test_every_engine_module_is_copied(self):
        engine = {path.stem for path in ROOT.glob("*.py") if not path.stem.startswith("test_")}
        self.assertEqual(sorted(engine - self.modules), [], "delivery modules missing from desktop/build.sh")
        self.assertEqual(sorted(self.modules - engine), [], "desktop/build.sh copies delivery modules that do not exist")

    def test_every_rule_file_and_guard_helper_is_copied(self):
        guard = (REPO / "agent-os" / "hooks" / "launchtower-guard.sh").read_text(encoding="utf-8")
        helpers = {f"scripts/{name}" for name in re.findall(r"resolve_helper ([\w.-]+\.py)", guard)}
        needed = {*launchtower.GUARD_RULES, *launchtower.LISTING_RULES, *helpers}
        self.assertTrue(helpers, "the guard no longer resolves helpers by name")
        self.assertEqual(sorted(needed - self.bundled), [], "files the engine or the guard reads, missing from the app")

    def test_the_data_tables_the_guard_and_the_listing_audit_read_are_followed_as_rules(self):
        guard = (REPO / "agent-os" / "hooks" / "launchtower-guard.sh").read_text(encoding="utf-8")
        listing = (REPO / "scripts" / "metadata-audit.py").read_text(encoding="utf-8")
        tables = {f"data/{name}" for name in re.findall(r"/\.\./data/([\w.-]+\.json)", guard)}
        vocabulary = {f"data/{name}" for name in re.findall(r'"data",\s*"([\w.-]+\.json)"', listing)}
        self.assertTrue(tables and vocabulary, "the guard or the listing audit no longer names its data the same way")
        self.assertEqual(sorted(tables - set(launchtower.GUARD_RULES)), [], "a table the guard reads is not a rule")
        self.assertEqual(sorted(vocabulary - set(launchtower.LISTING_RULES)), [], "a table the listing audit reads is not a rule")

    def test_every_data_file_the_engine_reads_is_copied(self):
        needed = set()
        for path in ROOT.glob("*.py"):
            if path.stem.startswith("test_"):
                continue
            text = path.read_text(encoding="utf-8")
            needed |= {f"data/{name}" for name in re.findall(r'"data"\s*/\s*"([\w.-]+\.json)"', text)}
            needed |= set(re.findall(r'["\'/](data/[\w.-]+\.json)', text))
        self.assertTrue(needed)
        self.assertEqual(sorted(needed - self.bundled), [], "data files the engine reads, missing from the app")
        self.assertEqual(sorted(name for name in self.bundled if not (REPO / name).is_file()), [],
                         "desktop/build.sh copies files that do not exist")

    def test_a_missing_rule_file_is_named_instead_of_a_raw_error(self):
        original = launchtower.ROOT
        with tempfile.TemporaryDirectory() as folder:
            launchtower.ROOT = Path(folder)
            try:
                with self.assertRaises(ValueError) as raised:
                    launchtower.rule_digests()
            finally:
                launchtower.ROOT = original
        message = str(raised.exception)
        self.assertIn("scripts/guard-context.py", message)
        self.assertIn("インストールが不完全", message)
        self.assertNotIn("Errno", message)
        self.assertEqual(set(launchtower.rule_digests()), {*launchtower.GUARD_RULES, *launchtower.LISTING_RULES})


if __name__ == "__main__":
    unittest.main()
