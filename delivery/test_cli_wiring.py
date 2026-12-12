"""How storegate.py is wired, so that a call starts fast without changing what it accepts.

The command line names some choices as literals and imports most modules on first use, so a call does not import every
module. These tests keep the literals equal to the constants they stand for, keep each deferred name importable, and keep
the modules a plain call does not need out of it."""
import argparse
import json
import subprocess
import sys
import unittest
from pathlib import Path

import storegate

ROOT = Path(__file__).resolve().parent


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
        self.parser = storegate.build_parser()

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

    def test_update_build_methods_follow_start(self):
        import start
        self.assertEqual(choices(self.parser, "update", "--method"), [key for key, _ in start.METHODS])

    def test_review_contact_variables_follow_stores(self):
        import preflight
        import stores
        self.assertEqual(preflight._REVIEW_CONTACT_ENV_KEYS, tuple(stores.REVIEW_CONTACT_ENV.values()))


class DeferredImportTests(unittest.TestCase):
    def test_every_deferred_module_can_be_imported(self):
        deferred = {name: value for name, value in vars(storegate).items() if isinstance(value, storegate._LazyModule)}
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
                              Path(storegate.__file__).read_text(encoding="utf-8"))

    def test_setting_an_attribute_reaches_the_module(self):
        import update
        original = update.OUTCOMES
        try:
            storegate.updating.OUTCOMES = ("changed",)
            self.assertEqual(update.OUTCOMES, ("changed",))
        finally:
            update.OUTCOMES = original
        self.assertIn("OUTCOMES", dir(storegate.updating))
        self.assertEqual(repr(storegate.updating), "<lazy module 'update'>")

    def test_deferred_readback_names_resolve(self):
        import readback
        import stores
        self.assertIs(readback.StoreError, stores.StoreError)
        self.assertIs(readback.Google, stores.Google)
        with self.assertRaises(AttributeError):
            readback.no_such_name  # noqa: B018

    def test_a_plain_call_does_not_import_the_store_clients(self):
        program = (
            f"import sys; sys.path.insert(0, {str(ROOT)!r}); sys.argv = ['storegate.py', '--help']\n"
            "import storegate, json\n"
            "print(json.dumps(sorted(m for m in sys.modules if m in "
            "('stores', 'apple_results', 'start', 'update', 'pages', 'device_capture', 'android_capture'))))\n"
        )
        result = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, timeout=60, check=True)
        self.assertEqual(json.loads(result.stdout), [])


if __name__ == "__main__":
    unittest.main()
