import argparse
import hashlib
import json
import plistlib
import re
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import call, patch

import device_capture
from device_capture import TIDY, XCRUN, booted_devices, check_out, next_name, shot, simctl, status_bar_is_clear
from launchtower import database, execute

PNG = b"\x89PNG\r\n\x1a\n"
UDID = "0A1B2C3D-4E5F-6789-ABCD-EF0123456789"
OTHER = "FFFFFFFF-0000-1111-2222-333333333333"
APP = "com.example.sample"
IPHONE_LARGE = (1290, 2796)  # Listed by Apple's page for a device size; read from data/store-screenshot-sizes.json.


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(width, height, color=2):
    data = PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0))
    return data + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b"")


def listing(*devices):
    """What `simctl list -j devices` returns: devices by runtime."""
    runtimes = {}
    for udid, name, state, kind in devices:
        runtimes.setdefault("com.apple.CoreSimulator.SimRuntime.iOS-27-2", []).append(
            {"udid": udid, "name": name, "state": state, "isAvailable": True,
             "deviceTypeIdentifier": f"com.apple.CoreSimulator.SimDeviceType.{kind}"})
    return {"devices": runtimes}


STANDARD = object()
# What `defaults read NSGlobalDomain AppleLanguages` and `... AppleLocale` printed on a real iOS 27.2 simulator (Xcode 27.2,
# a simulator in Japanese, read on 2026-12-09).
SYSTEM_LANGUAGES = '(\n    "ja-JP",\n    "en-JP"\n)\n'
SYSTEM_LOCALE = "ja_JP\n"


class Fake:
    """A stand-in for subprocess.run that answers like simctl and keeps every call.

    `launches` are the exit codes of the successive `launch` calls (all 0 when not given). `bundle` is what
    get_app_container prints. `after_launch` is the process list once any launch has happened (the same as `launchctl`
    when not given). `pictures` and `io_codes` are, for the successive screenshot calls, the picture that is written
    (None writes nothing) and the exit code; what is not given falls back to `picture` and `shot`. `gone_after` is the
    number of the launch after which the app is no longer in the process list."""
    def __init__(self, devices=None, launchctl=f"123\t0\tUIKitApplication:{APP}[0xabc][rb-legacy]\n", overrides="",
                 shot=0, override=0, clear=0, picture=STANDARD, raises=None, launches=(), bundle=None, container_code=0,
                 after_launch=None, pictures=None, io_codes=None, gone_after=None, system_languages=SYSTEM_LANGUAGES,
                 system_locale=SYSTEM_LOCALE, defaults_code=0, opens=(), gone_after_open=None):
        self.devices = devices if devices is not None else [(UDID, "iPhone 17 Pro Max", "Booted", "iPhone-17-Pro-Max")]
        self.launchctl, self.overrides, self.codes = launchctl, overrides, {"shot": shot, "override": override, "clear": clear}
        self.picture = png(*IPHONE_LARGE) if picture is STANDARD else picture
        self.raises = raises or {}
        self.launches, self.bundle, self.container_code, self.after_launch = list(launches), bundle, container_code, after_launch
        self.pictures, self.io_codes, self.gone_after = pictures, io_codes, gone_after
        self.opens, self.gone_after_open, self.opened = list(opens), gone_after_open, 0
        self.system_languages, self.system_locale, self.defaults_code = system_languages, system_locale, defaults_code
        self.launched = 0
        self.shots = 0
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        sub = argv[2]
        if sub == "launch":
            self.launched += 1
        if sub == "io":
            self.shots += 1
        if sub == "openurl":
            self.opened += 1
        if sub in self.raises and self.raises_now(argv, sub):
            raise self.raises[sub]
        done = lambda code=0, out="": subprocess.CompletedProcess(argv, code, out, "")
        if sub == "list":
            return done(0, json.dumps(listing(*self.devices)))
        if sub == "get_app_container":
            return done(self.container_code, f"{self.bundle}\n" if self.bundle is not None else "")
        if sub == "launch":
            return done(self.launches[self.launched - 1] if self.launched <= len(self.launches) else 0, f"{argv[-1]}: 1\n")
        if sub == "openurl":
            return done(self.opens[self.opened - 1] if self.opened <= len(self.opens) else 0)
        if sub == "spawn" and argv[4] == "defaults":
            return done(self.defaults_code, {"AppleLanguages": self.system_languages, "AppleLocale": self.system_locale}[argv[7]])
        if sub == "spawn":
            if self.gone_after is not None and self.launched >= self.gone_after:
                return done(0, "")
            if self.gone_after_open is not None and self.opened >= self.gone_after_open:
                return done(0, "")
            return done(0, self.after_launch if self.launched and self.after_launch is not None else self.launchctl)
        if sub == "status_bar":
            action = argv[4]
            return done(self.codes[{"list": "override", "override": "override", "clear": "clear"}[action]] if action != "list" else 0,
                        self.overrides if action == "list" else "")
        if sub == "io":
            code = self.io_codes[self.shots - 1] if self.io_codes and self.shots <= len(self.io_codes) else self.codes["shot"]
            picture = self.pictures[self.shots - 1] if self.pictures and self.shots <= len(self.pictures) else self.picture
            if code == 0 and picture is not None:
                Path(argv[-1]).write_bytes(picture)
            return done(code)
        raise AssertionError(f"unexpected simctl {sub}")

    def raises_now(self, argv, sub):
        """`status_bar_actions` limits an exception to those status bar actions, `launch_on` to those launch calls (1 is the first)."""
        if sub == "status_bar":
            return argv[4] in self.raises.get("status_bar_actions", (argv[4],))
        if sub == "launch":
            return self.launched in self.raises.get("launch_on", (self.launched,))
        if sub == "io":
            return self.shots in self.raises.get("io_on", (self.shots,))
        if sub == "openurl":
            return self.opened in self.raises.get("open_on", (self.opened,))
        return True

    def subs(self):
        return [(argv[2], argv[4] if argv[2] == "status_bar" else None) for argv, _ in self.calls]

    def defaults_calls(self):
        """The argument list of every `defaults` call, after `spawn <device>`."""
        return [argv[4:] for argv, _ in self.calls if argv[2] == "spawn" and argv[4] == "defaults"]

    def launch_args(self):
        """The argument list of every launch, after the app ID."""
        return [argv[6:] for argv, _ in self.calls if argv[2] == "launch"]

    def open_args(self):
        """The link of every openurl call, after the device ID."""
        return [argv[4:] for argv, _ in self.calls if argv[2] == "openurl"]


class Folders(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.playbook = self.root / "playbook"
        self.playbook.mkdir()
        self.out = self.root / "shots"

    def run_shot(self, fake, **kwargs):
        options = dict(udid=UDID, out=self.out, app=None, tidy=False, workspace=self.workspace, root=self.playbook)
        with patch("device_capture.subprocess.run", fake):
            return shot(**{**options, **kwargs})


class InputTests(unittest.TestCase):
    def test_device_ids_are_uuids_and_nothing_else(self):
        for good in (UDID, UDID.lower()):
            self.assertTrue(device_capture.valid_udid(good))
        for bad in ("", "x", UDID + "\n", UDID + " ", UDID[:-1], UDID + "0", "--help", "$(id)", UDID.replace("-", ""),
                    "0A1B2C3D-4E5F-6789-ABCD-EF012345678G", None, 5, f"{UDID}; rm -rf /", "０A1B2C3D-4E5F-6789-ABCD-EF0123456789"):
            self.assertFalse(device_capture.valid_udid(bad), repr(bad))

    def test_app_ids_are_bundle_id_shaped(self):
        for good in ("com.example.sample", "A1", "com.example.my_app-2"):
            self.assertTrue(device_capture.valid_app_id(good))
        for bad in ("", "-flag", ".hidden", "com example", "com.example;ls", "com.example\n", "$(id)", "a" * 156, "com/example",
                    "アプリ", "`id`", None):
            self.assertFalse(device_capture.valid_app_id(bad), repr(bad))


class RunnerTests(unittest.TestCase):
    def test_only_the_listed_subcommands_run_and_nothing_is_called_otherwise(self):
        with patch("device_capture.subprocess.run") as run:
            for args in (["boot", UDID], ["erase", UDID], ["delete", UDID], ["install", UDID, "/tmp/a.app"], ["uninstall", UDID, APP],
                         ["launch", UDID, APP], ["terminate", UDID, APP], ["shutdown", UDID], ["openurl", UDID, "https://example.com"],
                         ["--help"], [], ["list\0"], ["list", "a\0b"]):
                with self.subTest(args), self.assertRaises(ValueError):
                    simctl(args, 10)
            for timeout in (0, -1, None, "10", 1.5):
                with self.subTest(timeout), self.assertRaises(ValueError):
                    simctl(["list"], timeout)
            run.assert_not_called()

    def test_every_call_is_a_fixed_program_with_an_argument_list_a_timeout_and_no_shell(self):
        fake = Fake()
        with patch("device_capture.subprocess.run", fake):
            simctl(["list", "-j", "devices"], 20)
        argv, kwargs = fake.calls[0]
        self.assertEqual([XCRUN, "simctl", "list", "-j", "devices"], argv)
        self.assertEqual("/usr/bin/xcrun", XCRUN)
        self.assertEqual(20, kwargs["timeout"])
        self.assertIs(False, kwargs["shell"])
        self.assertEqual(subprocess.DEVNULL, kwargs["stdin"])

    def test_the_source_never_uses_a_shell_or_starts_a_device(self):
        source = Path(device_capture.__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"shell\s*=\s*True|os\.system|os\.popen|Popen|check_output|\bshlex\b", source))
        self.assertEqual(("list", "io", "status_bar", "spawn", "launch", "get_app_container", "openurl"), device_capture.ALLOWED)
        self.assertNotRegex(" ".join(device_capture.ALLOWED), r"boot|install|erase|delete|terminate|shutdown")

    def test_a_missing_tool_a_timeout_and_an_os_error_become_messages_without_a_trace(self):
        cases = ((FileNotFoundError("x"), "xcrun simctl"), (subprocess.TimeoutExpired(["xcrun"], 20), "20秒"), (PermissionError("x"), "xcrun simctl"))
        for error, word in cases:
            with self.subTest(type(error).__name__), patch("device_capture.subprocess.run", side_effect=error), \
                    self.assertRaisesRegex(ValueError, word):
                simctl(["list", "-j", "devices"], 20)


class ListTests(unittest.TestCase):
    def test_only_running_simulators_are_listed_and_none_is_started(self):
        fake = Fake(devices=[(OTHER, "iPad Pro", "Booted", "iPad-Pro-13-inch-M5"), (UDID, "iPhone 17", "Booted", "iPhone-17"),
                             ("11111111-2222-3333-4444-555555555555", "iPhone 16", "Shutdown", "iPhone-16"),
                             ("22222222-2222-3333-4444-555555555555", "Apple Watch", "Booted", "Apple-Watch-Series-11-46mm")])
        with patch("device_capture.subprocess.run", fake):
            result = device_capture.list_devices()
        self.assertEqual(["Apple Watch", "iPad Pro", "iPhone 17"], [item["name"] for item in result["devices"]])
        self.assertEqual({"other", "ipad", "iphone"}, {item["kind"] for item in result["devices"]})
        self.assertEqual(3, result["count"])
        self.assertEqual([("list", None)], fake.subs())

    def test_an_empty_list_says_what_to_do_instead(self):
        with patch("device_capture.subprocess.run", Fake(devices=[])):
            result = device_capture.list_devices()
        self.assertEqual([], result["devices"])
        self.assertTrue(any("自分で起動" in note for note in result["notes"]))

    def test_a_device_with_a_bad_id_or_a_hostile_name_is_cleaned_or_left_out(self):
        fake = Fake(devices=[("not-a-uuid", "x", "Booted", "iPhone-17"), (UDID, "iPhone\x1b[31m " + "x" * 200, "Booted", "iPhone-17")])
        with patch("device_capture.subprocess.run", fake):
            devices = booted_devices()
        self.assertEqual([UDID], [item["udid"] for item in devices])
        self.assertNotIn("\x1b", devices[0]["name"])
        self.assertLessEqual(len(devices[0]["name"]), 100)

    def test_an_unreadable_answer_is_an_error(self):
        for out, code in (("not json", 0), ('{"devices": []}', 1), ('{"devices": [1]}', 0), ("{}", 0), ('{"devices": 3}', 0)):
            fake = lambda argv, **kw: subprocess.CompletedProcess(argv, code, out, "")
            with self.subTest(out), patch("device_capture.subprocess.run", fake):
                if out == '{"devices": []}' and code == 0:
                    continue
                with self.assertRaisesRegex(ValueError, "一覧を読めません"):
                    booted_devices()


class OutTests(Folders):
    def test_the_folder_is_outside_the_workspace_the_playbook_and_the_store_packs(self):
        for bad in (self.workspace, self.workspace / "s", self.playbook, self.playbook / "s"):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, "外のフォルダ"):
                check_out(bad, self.workspace, self.playbook)
        for part in ("07_submission", "02_images"):
            with self.subTest(part), self.assertRaisesRegex(ValueError, "素材パック"):
                check_out(self.root / "pack" / part / "screenshots", self.workspace, self.playbook)

    def test_a_link_a_file_and_a_missing_parent_are_refused_and_a_folder_with_files_is_fine(self):
        link = self.root / "link"
        link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "リンク"):
            check_out(link, self.workspace, self.playbook)
        (self.root / "file").write_text("x")
        with self.assertRaisesRegex(ValueError, "フォルダ"):
            check_out(self.root / "file", self.workspace, self.playbook)
        with self.assertRaisesRegex(ValueError, "親フォルダ"):
            check_out(self.root / "nope" / "shots", self.workspace, self.playbook)
        self.out.mkdir()
        (self.out / "01.png").write_bytes(b"mine")
        self.assertEqual(self.out.resolve(), check_out(self.out, self.workspace, self.playbook))

    def test_names_count_up_and_stop_at_the_limit(self):
        self.out.mkdir()
        self.assertEqual("01.png", next_name(self.out))
        (self.out / "01.png").write_bytes(b"x")
        (self.out / "03.png").write_bytes(b"x")
        self.assertEqual("02.png", next_name(self.out))
        for number in range(1, 100):
            (self.out / f"{number:02d}.png").write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "99枚"):
            next_name(self.out)


class StatusBarTests(unittest.TestCase):
    def test_only_an_empty_answer_counts_as_nothing_overridden(self):
        for text in ("", "  \n", "No overrides", "There are no status bar overrides."):
            self.assertTrue(status_bar_is_clear(text), repr(text))
        for text in ("Time: 9:41", "time = 9:41\nbatteryLevel = 100", "Overrides: 1", "something else entirely"):
            self.assertFalse(status_bar_is_clear(text), repr(text))

    def test_the_answer_of_a_real_simulator_with_nothing_overridden_is_its_two_header_lines(self):
        # Read on a real iOS 27.2 simulator (Xcode 27.2) on 2026-12-09, with `cat -et`: two lines and nothing after them.
        fresh = "Current Status Bar Overrides:\n=============================\n"
        for text in (fresh, fresh.rstrip("\n"), fresh.replace("\n", "\r\n"), "\n" + fresh + "\n", "  Current Status Bar Overrides:  \n=====\n"):
            self.assertTrue(status_bar_is_clear(text), repr(text))

    def test_the_same_header_with_anything_after_it_is_somebody_elses_override(self):
        header = "Current Status Bar Overrides:\n=============================\n"
        for text in (header + "Time: 1:11\n", header + "Time: 9:41\nBattery Level: 100\n", header + "x\n", header + "\n=\n",
                     "Current Status Bar Overrides:\n", "Current Status Bar Overrides:\nTime: 1:11\n=====\n",
                     "Current Status Bar Overrides:\nTime: 1:11\n", "Current Status Bar Overrides:\nnothing\n",
                     "Current Status Bar Overrides\n=====\n", "Some Other Header:\n=============================\n"):
            self.assertFalse(status_bar_is_clear(text), repr(text))


class ShotTests(Folders):
    def test_one_shot_without_the_tidy_touches_nothing_on_the_device(self):
        fake = Fake()
        result = self.run_shot(fake)
        self.assertEqual([("list", None), ("io", None)], fake.subs())
        picture = self.out / "01.png"
        self.assertEqual(picture.read_bytes(), png(*IPHONE_LARGE))
        self.assertEqual(str(picture.resolve()), str(Path(result["file"]["path"]).resolve()))
        self.assertEqual((1290, 2796), (result["file"]["width"], result["file"]["height"]))
        self.assertEqual(len(picture.read_bytes()), result["file"]["bytes"])
        import hashlib
        self.assertEqual(hashlib.sha256(picture.read_bytes()).hexdigest(), result["file"]["sha256"])
        self.assertEqual({"requested": False, "changed": False, "restored": None}, result["status_bar"])
        self.assertEqual(["01.png"], sorted(path.name for path in self.out.iterdir()))
        self.assertTrue(any("パックには入れていません" in note for note in result["notes"]))

    def test_the_screenshot_command_is_a_png_without_the_display_mask_and_goes_to_a_temporary_name(self):
        fake = Fake()
        self.run_shot(fake)
        argv = [call for call, _ in fake.calls if call[2] == "io"][0]
        self.assertEqual(["io", UDID, "screenshot", "--type=png", "--mask=ignored"], argv[2:7])
        self.assertTrue(argv[-1].startswith(str(self.out.resolve())) and argv[-1].endswith(".part"))
        self.assertTrue(argv[-1].startswith("/"))

    def test_every_call_has_the_fixed_program_a_listed_subcommand_a_timeout_and_no_shell(self):
        fake = Fake()
        self.run_shot(fake, app=APP, tidy=True)
        for argv, kwargs in fake.calls:
            self.assertEqual([XCRUN, "simctl"], argv[:2])
            self.assertIn(argv[2], device_capture.ALLOWED)
            self.assertTrue(all(isinstance(item, str) for item in argv))
            self.assertIs(False, kwargs.get("shell"))
            self.assertGreater(kwargs["timeout"], 0)

    def test_the_size_is_judged_from_apples_page_and_a_size_it_does_not_list_is_not_guessed(self):
        self.assertEqual("listed", self.run_shot(Fake())["size"]["state"])
        self.assertTrue(self.run_shot(Fake(), out=self.root / "b")["size"]["classes"])
        odd = self.run_shot(Fake(picture=png(1000, 1000)), out=self.root / "c")["size"]
        self.assertEqual(("not_listed", []), (odd["state"], odd["classes"]))
        self.assertIn("推測で当てはめません", odd["message"])

    def test_the_tidy_is_set_before_the_shot_and_cleared_after_it(self):
        fake = Fake()
        result = self.run_shot(fake, tidy=True)
        self.assertEqual([("list", None), ("status_bar", "list"), ("status_bar", "override"), ("io", None), ("status_bar", "clear")],
                         fake.subs())
        override = [argv for argv, _ in fake.calls if argv[2] == "status_bar" and argv[4] == "override"][0]
        self.assertEqual(["status_bar", UDID, "override", *TIDY], override[2:])
        self.assertEqual({"requested": True, "changed": True, "restored": True}, result["status_bar"])
        self.assertTrue(any("元に戻しました" in note for note in result["notes"]))

    def test_the_tidy_is_cleared_when_the_shot_fails_in_every_way(self):
        cases = (("simctl exits non-zero", Fake(shot=1)),
                 ("no file appears", Fake(picture=None)),
                 ("not a png", Fake(picture=b"hello")),
                 ("times out", Fake(raises={"io": subprocess.TimeoutExpired(["xcrun"], 30)})),
                 ("tool vanishes", Fake(raises={"io": FileNotFoundError("x")})),
                 ("override half applied", Fake(override=1)))
        for label, fake in cases:
            out = self.root / label.replace(" ", "-")
            with self.subTest(label), self.assertRaises(ValueError):
                self.run_shot(fake, out=out, tidy=True)
            self.assertEqual(("status_bar", "clear"), fake.subs()[-1], label)
            self.assertFalse(out.exists(), label)

    def test_the_tidy_is_cleared_when_the_run_is_interrupted(self):
        fake = Fake(raises={"io": KeyboardInterrupt()})
        with self.assertRaises(KeyboardInterrupt):
            self.run_shot(fake, tidy=True)
        self.assertEqual(("status_bar", "clear"), fake.subs()[-1])

    def test_a_terminate_or_hang_up_signal_clears_the_tidy_and_the_way_back_is_said_first(self):
        import contextlib
        import io
        import os
        import signal
        for number in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=number):
                before = {name: signal.getsignal(name) for name in (signal.SIGTERM, signal.SIGHUP)}
                fake = Fake()
                told = io.StringIO()
                with patch("device_capture.grab", side_effect=lambda *a, **k: os.kill(os.getpid(), number)), \
                     contextlib.redirect_stderr(told), self.assertRaises(SystemExit) as caught:
                    self.run_shot(fake, tidy=True)
                self.assertEqual(128 + int(number), caught.exception.code)
                self.assertEqual(("status_bar", "clear"), fake.subs()[-1])
                self.assertIn(f"xcrun simctl status_bar {UDID} clear", told.getvalue())
                self.assertEqual(before, {name: signal.getsignal(name) for name in (signal.SIGTERM, signal.SIGHUP)})

    def test_a_clear_that_fails_says_how_to_clear_by_hand_after_a_good_shot(self):
        result = self.run_shot(Fake(clear=1), tidy=True)
        self.assertEqual({"requested": True, "changed": True, "restored": False,
                          "restore_command": f"xcrun simctl status_bar {UDID} clear"}, result["status_bar"])
        self.assertTrue(any(f"xcrun simctl status_bar {UDID} clear" in note for note in result["notes"]))
        self.assertTrue((self.out / "01.png").is_file())

    def test_a_clear_that_fails_says_how_to_clear_by_hand_after_a_failed_shot(self):
        for fake in (Fake(shot=1, clear=1), Fake(shot=1, raises={"status_bar": subprocess.TimeoutExpired(["xcrun"], 15),
                                                                "status_bar_actions": ("clear",)})):
            with self.subTest(), self.assertRaisesRegex(ValueError, f"xcrun simctl status_bar {UDID} clear"):
                self.run_shot(fake, tidy=True, out=self.root / "x")

    def test_a_simulator_that_answers_with_only_its_header_is_tidied_and_cleared(self):
        fake = Fake(overrides="Current Status Bar Overrides:\n=============================\n")
        result = self.run_shot(fake, tidy=True)
        self.assertEqual([("list", None), ("status_bar", "list"), ("status_bar", "override"), ("io", None), ("status_bar", "clear")], fake.subs())
        self.assertEqual({"requested": True, "changed": True, "restored": True}, result["status_bar"])

    def test_a_simulator_that_answers_with_its_header_and_an_override_is_left_alone(self):
        fake = Fake(overrides="Current Status Bar Overrides:\n=============================\nTime: 1:11\n")
        with self.assertRaisesRegex(ValueError, "上書きが残っています"):
            self.run_shot(fake, tidy=True)
        self.assertEqual([("list", None), ("status_bar", "list")], fake.subs())

    def test_overrides_someone_else_set_are_not_touched(self):
        fake = Fake(overrides="Time: 10:00")
        with self.assertRaisesRegex(ValueError, "上書きが残っています"):
            self.run_shot(fake, tidy=True)
        self.assertEqual([("list", None), ("status_bar", "list")], fake.subs())
        self.assertFalse(self.out.exists())

    def test_an_unreadable_status_bar_stops_before_any_change(self):
        class NoList(Fake):
            def __call__(self, argv, **kwargs):
                if argv[2] == "status_bar" and argv[4] == "list":
                    self.calls.append((list(argv), kwargs))
                    return subprocess.CompletedProcess(argv, 1, "", "")
                return super().__call__(argv, **kwargs)
        fake = NoList()
        with self.assertRaisesRegex(ValueError, "変更せずに中止"):
            self.run_shot(fake, tidy=True)
        self.assertNotIn(("status_bar", "override"), fake.subs())
        self.assertNotIn(("status_bar", "clear"), fake.subs())

    def test_a_device_that_is_not_running_is_never_started(self):
        for fake in (Fake(devices=[]), Fake(devices=[(OTHER, "iPhone", "Booted", "iPhone-17")]),
                     Fake(devices=[(UDID, "iPhone", "Shutdown", "iPhone-17")])):
            with self.subTest(), self.assertRaisesRegex(ValueError, "起動しません"):
                self.run_shot(fake)
            self.assertEqual([("list", None)], fake.subs())
            self.assertFalse(self.out.exists())

    def test_a_lower_case_id_matches_and_the_listed_id_is_what_is_passed_on(self):
        fake = Fake()
        self.run_shot(fake, udid=UDID.lower())
        self.assertEqual(UDID, [argv for argv, _ in fake.calls if argv[2] == "io"][0][3])

    def test_an_app_that_is_not_running_is_never_started_and_nothing_is_changed(self):
        fake = Fake(launchctl="1\t0\tUIKitApplication:com.example.other[0x1]\n")
        with self.assertRaisesRegex(ValueError, "起動していません"):
            self.run_shot(fake, app=APP, tidy=True)
        self.assertEqual([("list", None), ("spawn", None)], fake.subs())
        self.assertFalse(self.out.exists())

    def test_an_app_whose_id_starts_the_same_is_not_taken_for_the_one_asked_for(self):
        fake = Fake(launchctl=f"1\t0\tUIKitApplication:{APP}2[0x1]\n")
        with self.assertRaisesRegex(ValueError, "起動していません"):
            self.run_shot(fake, app=APP)

    def test_an_app_that_is_running_is_checked_and_the_shot_goes_on(self):
        fake = Fake()
        result = self.run_shot(fake, app=APP)
        self.assertEqual(APP, result["app"])
        self.assertEqual([("list", None), ("spawn", None), ("io", None)], fake.subs())
        spawn = [argv for argv, _ in fake.calls if argv[2] == "spawn"][0]
        self.assertEqual(["spawn", UDID, "launchctl", "list"], spawn[2:])
        self.assertFalse(any("確認していません" in note for note in result["notes"]))

    def test_without_an_app_the_result_says_the_app_was_not_checked(self):
        self.assertTrue(any("確認していません" in note for note in self.run_shot(Fake())["notes"]))

    def test_bad_values_are_refused_before_any_call(self):
        for kwargs in ({"udid": "x"}, {"udid": f"{UDID};id"}, {"app": "com.example;id"}, {"app": "-flag"}, {"app": ""},
                       {"out": self.workspace / "s"}, {"out": self.root / "07_submission" / "s"}):
            fake = Fake()
            with self.subTest(kwargs), self.assertRaises(ValueError):
                self.run_shot(fake, **kwargs)
            self.assertEqual([], fake.calls)

    def test_a_picture_is_never_replaced_and_a_leftover_part_file_is_not_kept(self):
        self.out.mkdir()
        (self.out / "01.png").write_bytes(b"mine")
        result = self.run_shot(Fake())
        self.assertEqual("02.png", result["file"]["name"])
        self.assertEqual(b"mine", (self.out / "01.png").read_bytes())
        self.assertEqual(["01.png", "02.png"], sorted(path.name for path in self.out.iterdir()))

    def test_a_failed_shot_into_a_folder_that_exists_leaves_it_as_it_was(self):
        self.out.mkdir()
        (self.out / "01.png").write_bytes(b"mine")
        with self.assertRaises(ValueError):
            self.run_shot(Fake(shot=1))
        self.assertEqual(["01.png"], sorted(path.name for path in self.out.iterdir()))

    def test_the_result_holds_no_picture_and_no_file_content(self):
        text = json.dumps(self.run_shot(Fake()), ensure_ascii=False)
        self.assertNotIn("IHDR", text)
        self.assertLess(len(text), 4000)


class CommandTests(Folders):
    def call(self, **kwargs):
        with database(self.workspace) as db:
            options = {"language": None, "relaunch": False, "locale": None, "wait": None, "open_url": None, "open_wait": None, **kwargs}
            return execute(self.workspace, db, argparse.Namespace(command="device-capture", **options))

    def counts(self):
        with database(self.workspace) as db:
            return {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}

    def test_list_and_shot_run_through_the_command_and_save_nothing_in_storegate(self):
        before = self.counts()
        with patch("device_capture.subprocess.run", Fake()):
            listed = self.call(device_action="list")["device_capture"]
            taken = self.call(device_action="shot", device=UDID, out=str(self.out), app=APP, clean_status_bar=True)["device_capture"]
        self.assertEqual(1, listed["count"])
        self.assertEqual("01.png", taken["file"]["name"])
        self.assertEqual({"requested": True, "changed": True, "restored": True}, taken["status_bar"])
        self.assertEqual(before, self.counts())

    def test_the_command_refuses_an_output_folder_inside_the_workspace(self):
        with patch("device_capture.subprocess.run", Fake()), self.assertRaisesRegex(ValueError, "外のフォルダ"):
            self.call(device_action="shot", device=UDID, out=str(self.workspace / "shots"), app=None, clean_status_bar=False)


def launch_form(*extra):
    return ["launch", "--terminate-running-process", UDID, APP, *extra]


class ShapeTests(unittest.TestCase):
    """simctl() runs a call only when it has exactly one of the shapes this module makes."""
    GOOD = (["list", "-j", "devices"], ["spawn", UDID, "launchctl", "list"], ["get_app_container", UDID, APP],
            ["status_bar", UDID, "list"], ["status_bar", UDID, "clear"], ["status_bar", UDID, "override", *TIDY],
            ["io", UDID, "screenshot", "--type=png", "--mask=ignored", "/tmp/shots/.shot-0A1B2C3D.part"],
            launch_form(), launch_form("-AppleLanguages", "(ja-JP)"), launch_form("-AppleLanguages", "(ja)"),
            launch_form("-AppleLanguages", "(zh-Hans)", "-AppleLocale", "ja_JP"),
            ["openurl", UDID, "myapp://screen"], ["openurl", UDID, "prefs:root=General"], ["openurl", UDID, "myapp://a?b=1&c=%E3%81%82#d"],
            ["spawn", UDID, "defaults", "read", "NSGlobalDomain", "AppleLanguages"],
            ["spawn", UDID, "defaults", "read", "NSGlobalDomain", "AppleLocale"])
    BAD = (["list"], ["list", "-j", "runtimes"], ["list", "-j", "devices", "x"],
           ["spawn", UDID, "sh", "-c", "id"], ["spawn", UDID, "launchctl", "list", "x"], ["spawn", UDID, "launchctl", "remove", "x"], ["spawn", UDID],
           ["get_app_container", UDID, APP, "data"], ["get_app_container", UDID], ["get_app_container", "x", APP], ["get_app_container", UDID, "-x"],
           ["status_bar", UDID], ["status_bar", UDID, "list", "x"], ["status_bar", UDID, "override"], ["status_bar", UDID, "override", "--time", "1:11"],
           ["io", UDID, "screenshot", "--type=jpeg", "--mask=ignored", "/tmp/a.part"], ["io", UDID, "screenshot", "--type=png", "/tmp/a.part"],
           ["io", UDID, "screenshot", "--type=png", "--mask=ignored", "relative.part"], ["io", UDID, "screenshot", "--type=png", "--mask=ignored", "/tmp/a.png"],
           ["io", UDID, "recordVideo", "--type=png", "--mask=ignored", "/tmp/a.part"],
           ["io", UDID, "screenshot", "--display=external", "--type=png", "--mask=ignored", "/tmp/a.part"],
           ["launch", UDID, APP], ["launch", "--terminate-running-process", UDID], launch_form("--console"),
           ["launch", "--terminate-running-process", "--console", UDID, APP], ["launch", "--console", UDID, APP],
           ["launch", "--terminate-running-process", UDID, APP, "--stdout=/tmp/x"], launch_form("-NSDoubleLocalizedStrings", "YES"),
           launch_form("-AppleLanguages"), launch_form("-AppleLanguages", "ja-JP"), launch_form("-AppleLanguages", "(ja_JP)"),
           launch_form("-AppleLanguages", "(ja-jp)"), launch_form("-AppleLanguages", "(ja;id)"), launch_form("-AppleLanguages", "()"),
           launch_form("-AppleLanguages", "(--console)"), launch_form("-AppleLocale", "ja_JP"),
           launch_form("-AppleLocale", "ja_JP", "-AppleLanguages", "(ja)"), launch_form("-AppleLanguages", "(ja)", "-AppleLocale"),
           launch_form("-AppleLanguages", "(ja)", "-AppleLocale", "ja-JP"), launch_form("-AppleLanguages", "(ja)", "-AppleLocale", "JA_JP"),
           launch_form("-AppleLanguages", "(ja)", "-AppleLocale", "ja_JP", "-x", "1"), launch_form("-AppleLanguages", "(ja)", "x"),
           launch_form("-AppleLanguages", "(en=en_GB)"), launch_form("-AppleLanguages", "(en)", "-AppleLocale", "en=en_GB"),
           ["launch", "--terminate-running-process", "x", APP], ["launch", "--terminate-running-process", UDID, "-x"],
           ["install", UDID, "/tmp/a.app"], ["terminate", UDID, APP], ["boot", UDID],
           ["openurl", UDID], ["openurl", UDID, "myapp://a", "myapp://b"], ["openurl", "x", "myapp://a"], ["openurl", UDID, "https://example.com"],
           ["openurl", UDID, "--help"], ["openurl", UDID, "-x://a"], ["openurl", UDID, "myapp://a b"], ["openurl", UDID, "myapp://a\n"],
           ["openurl", UDID, "myapp://日本語"], ["openurl", UDID, "myapp:"], ["openurl", UDID, "myapp"], ["openurl", UDID, ""],
           ["openurl", "--help", "myapp://a"],
           # The simulator's own settings are read and never written: only these two keys, only `read`, only the global domain.
           ["spawn", UDID, "defaults", "write", "NSGlobalDomain", "AppleLanguages"], ["spawn", UDID, "defaults", "write", "NSGlobalDomain", "AppleLocale"],
           ["spawn", UDID, "defaults", "write", "NSGlobalDomain", "AppleLanguages", "-array", "ja"],
           ["spawn", UDID, "defaults", "delete", "NSGlobalDomain", "AppleLanguages"], ["spawn", UDID, "defaults", "import", "NSGlobalDomain", "AppleLanguages"],
           ["spawn", UDID, "defaults", "read", "NSGlobalDomain"], ["spawn", UDID, "defaults", "read", "NSGlobalDomain", "AppleLanguages", "x"],
           ["spawn", UDID, "defaults", "read", "NSGlobalDomain", "AppleKeyboards"], ["spawn", UDID, "defaults", "read", "NSGlobalDomain", "AppleLanguage"],
           ["spawn", UDID, "defaults", "read", "NSGlobalDomain", "applelanguages"], ["spawn", UDID, "defaults", "read", "NSGlobalDomain", "AppleLanguages "],
           ["spawn", UDID, "defaults", "read", "-g", "AppleLanguages"], ["spawn", UDID, "defaults", "read", "com.apple.springboard", "AppleLanguages"],
           ["spawn", UDID, "defaults", "read", "NSGlobalDomain", "-array"], ["spawn", UDID, "defaults", "read", "AppleLanguages"],
           ["spawn", UDID, "defaults"], ["spawn", UDID, "defaults", "read"], ["spawn", "x", "defaults", "read", "NSGlobalDomain", "AppleLanguages"],
           ["spawn", "--standalone", UDID, "defaults", "read", "NSGlobalDomain", "AppleLanguages"],
           ["spawn", UDID, "launchctl", "read", "NSGlobalDomain", "AppleLanguages"], ["spawn", UDID, "sh", "read", "NSGlobalDomain", "AppleLanguages"],
           ["spawn", UDID, "/usr/bin/defaults", "read", "NSGlobalDomain", "AppleLanguages"])

    def test_every_call_this_module_makes_has_an_allowed_shape(self):
        for args in self.GOOD:
            with self.subTest(args):
                self.assertTrue(device_capture.allowed_shape(args))

    def test_every_other_shape_is_refused_before_anything_runs(self):
        with patch("device_capture.subprocess.run") as run:
            for args in self.BAD:
                with self.subTest(args):
                    self.assertFalse(device_capture.allowed_shape(args))
                    with self.assertRaises(ValueError):
                        simctl(args, 10)
            run.assert_not_called()

    def test_an_allowed_shape_runs_as_one_argument_list_with_the_program_in_front(self):
        fake = Fake()
        with patch("device_capture.subprocess.run", fake):
            simctl(launch_form("-AppleLanguages", "(ja-JP)", "-AppleLocale", "ja_JP"), 30)
        argv, kwargs = fake.calls[0]
        self.assertEqual([XCRUN, "simctl", *launch_form("-AppleLanguages", "(ja-JP)", "-AppleLocale", "ja_JP")], argv)
        self.assertEqual((30, False), (kwargs["timeout"], kwargs["shell"]))

    def test_the_tidy_values_are_not_a_free_form(self):
        self.assertFalse(device_capture.allowed_shape(["status_bar", UDID, "override", *TIDY, "--batteryLevel", "1"]))
        self.assertFalse(device_capture.allowed_shape(["status_bar", UDID, "override", *TIDY[:-2]]))


class LanguageTagTests(unittest.TestCase):
    def test_a_tag_is_spelled_the_standard_way(self):
        for given, expected in (("ja", "ja"), ("JA", "ja"), ("ja-jp", "ja-JP"), ("en-US", "en-US"), ("zh-hans", "zh-Hans"),
                                ("zh-Hans-CN", "zh-Hans-CN"), ("zh-hant-tw", "zh-Hant-TW"), ("es-419", "es-419"), ("fil-ph", "fil-PH")):
            with self.subTest(given):
                self.assertEqual(expected, device_capture.canonical_language(given))

    def test_anything_else_is_not_a_language(self):
        for bad in ("", "j", "japanese", "ja_JP", "ja JP", "-ja", "ja-", "ja--JP", "ja-JP-x", "ja-JPN", "ja;id", "(ja)", "--console",
                    "ja\n", " ja", "ja ", "ＪＡ", "日本語", "ja-" + "x" * 30, "a" * 40, None, 5, ["ja"], "ja-JP-Hans"):
            with self.subTest(repr(bad)):
                self.assertIsNone(device_capture.canonical_language(bad))

    def test_a_locale_is_made_only_from_a_language_that_names_a_region_and_nothing_else(self):
        for language, locale in (("ja-JP", "ja_JP"), ("en-US", "en_US"), ("pt-BR", "pt_BR"), ("fil-PH", "fil_PH"),
                                 ("ja", None), ("zh-Hans", None), ("zh-Hans-CN", None), ("es-419", None)):
            with self.subTest(language):
                self.assertEqual(locale, device_capture.default_locale(language))

    def test_the_folder_that_serves_a_language_is_the_exact_tag_then_less_of_it(self):
        folders = ["en", "ja", "pt-BR", "zh-Hans"]
        for language, found in (("ja", "ja"), ("ja-JP", "ja"), ("en-US", "en"), ("pt-BR", "pt-BR"), ("zh-Hans", "zh-Hans"),
                                ("zh-Hans-CN", "zh-Hans"), ("PT-br", "pt-BR"), ("pt-PT", None), ("pt", None), ("zh-Hant", None),
                                ("zh", None), ("fr", None), ("ko-KR", None)):
            with self.subTest(language):
                self.assertEqual(found, device_capture.match_language(language, folders))
        self.assertIsNone(device_capture.match_language("ja", []))

    def test_a_folder_written_with_an_underscore_serves_the_language_written_with_a_hyphen(self):
        # Apple's own apps name their folders this way (read in the iOS 27.2 simulator on 2026-12-09).
        folders = ["en", "en_GB", "es_419", "pt_BR", "zh_CN"]
        for language, found in (("en-GB", "en_GB"), ("EN-gb", "en_GB"), ("en-US", "en"), ("pt-BR", "pt_BR"), ("es-419", "es_419"),
                                ("zh-CN", "zh_CN"), ("pt", None), ("pt-PT", None), ("es-MX", None), ("zh-Hans", None), ("zh-Hans-CN", None)):
            with self.subTest(language):
                self.assertEqual(found, device_capture.match_language(language, folders))

    def test_chinese_with_a_region_reaches_the_folder_of_its_script(self):
        folders = ["en", "zh-Hans", "zh-Hant"]
        for language, found in (("zh-TW", "zh-Hant"), ("zh-HK", "zh-Hant"), ("zh_MO", "zh-Hant"), ("zh-CN", "zh-Hans"),
                                ("zh-SG", "zh-Hans"), ("ZH-tw", "zh-Hant"), ("zh", None), ("zh-US", None)):
            with self.subTest(language):
                self.assertEqual(found, device_capture.match_language(language, folders))
        # A folder named for the region itself still wins, and a script folder with the region is taken before the bare one.
        self.assertEqual("zh_TW", device_capture.match_language("zh-TW", ["zh-Hant", "zh_TW"]))
        self.assertEqual("zh-Hant-HK", device_capture.match_language("zh-HK", ["zh-Hant", "zh-Hant-HK"]))
        self.assertEqual("zh", device_capture.match_language("zh-TW", ["zh", "en"]))

    def test_when_an_app_has_both_spellings_of_a_folder_the_hyphen_one_is_taken_in_either_order(self):
        for folders in (["pt-BR", "pt_BR"], ["pt_BR", "pt-BR"]):
            with self.subTest(folders):
                self.assertEqual("pt-BR", device_capture.match_language("pt-BR", folders))


class Languages(Folders):
    """A simulator with an app installed: a bundle with language folders, and the app running."""
    def setUp(self):
        super().setUp()
        self.bundle = self.root / "Containers" / "Bundle" / "Application" / "ABC" / "Sample.app"
        self.bundle.mkdir(parents=True)
        for name in ("Base.lproj", "en.lproj", "ja.lproj", "zh-Hans.lproj", "pt-BR.lproj"):
            (self.bundle / name).mkdir()
        (self.bundle / "fr.lproj").write_text("a file, not a language folder")
        (self.bundle / "Info.plist").write_text("x")
        self.sleep = patch("device_capture.time.sleep").start()
        self.addCleanup(patch.stopall)

    def fake(self, **kwargs):
        return Fake(bundle=self.bundle, **kwargs)

    def go(self, fake, **kwargs):
        return self.run_shot(fake, **{"app": APP, "language": "ja-JP", "relaunch": True, **kwargs})


class OptionTests(Languages):
    def refused(self, pattern, **kwargs):
        fake = self.fake()
        with self.assertRaisesRegex(ValueError, pattern):
            self.run_shot(fake, **kwargs)
        self.assertEqual([], fake.calls)
        self.assertFalse(self.out.exists())

    def test_the_app_is_restarted_only_when_asked_for_in_so_many_words(self):
        self.refused("--relaunch", app=APP, language="ja-JP")
        self.refused("--relaunch", app=APP, language="ja-JP", relaunch=False)
        self.refused("--app", language="ja-JP", relaunch=True)
        self.refused("--app", language="ja-JP")

    def test_the_other_options_mean_nothing_without_a_language(self):
        self.refused("--language", app=APP, relaunch=True)
        self.refused("--language", app=APP, locale="ja_JP")
        self.refused("--language", app=APP, wait=5)
        self.refused("--language", relaunch=True, locale="ja_JP", wait=1)

    def test_bad_languages_locales_and_waits_are_refused_before_any_call(self):
        for language in ("japanese", "ja_JP", "ja;id", "--console", "", "ja\n", "(ja)"):
            with self.subTest(language):
                self.refused("言語の形", app=APP, relaunch=True, language=language)
        for locale in ("ja-JP", "JA_JP", "ja_jp", "ja", "ja_JP;id", "", "--x", 5):
            with self.subTest(locale):
                self.refused("--locale", app=APP, relaunch=True, language="ja", locale=locale)
        for wait in (-1, 121, 1000, "3", "", 1.5, True, [3]):
            with self.subTest(wait):
                self.refused("--wait", app=APP, relaunch=True, language="ja", wait=wait)

    def test_the_limits_of_the_wait_are_allowed(self):
        for wait in (0, 1, 120):
            with self.subTest(wait):
                self.go(self.fake(), wait=wait, out=self.root / f"w{wait}")
                self.sleep.assert_called_with(wait)

    def test_a_shot_without_a_language_never_restarts_anything_or_waits(self):
        fake = self.fake()
        result = self.run_shot(fake, app=APP)
        self.assertEqual([("list", None), ("spawn", None), ("io", None)], fake.subs())
        self.assertNotIn("language", result)
        self.sleep.assert_not_called()


class RelaunchTests(Languages):
    def test_the_app_is_restarted_in_the_language_then_shot_then_started_again_without_it(self):
        fake = self.fake()
        result = self.go(fake)
        self.assertEqual([("list", None), ("spawn", None), ("get_app_container", None), ("spawn", None), ("spawn", None),
                          ("launch", None), ("spawn", None), ("io", None), ("launch", None)], fake.subs())
        self.assertEqual([["-AppleLanguages", "(ja-JP)", "-AppleLocale", "ja_JP"], []], fake.launch_args())
        first = [argv for argv, _ in fake.calls if argv[2] == "launch"][0]
        self.assertEqual([XCRUN, "simctl", "launch", "--terminate-running-process", UDID, APP], first[:6])
        self.assertEqual({"requested": "ja-JP", "locale": "ja_JP", "matched_folder": "ja", "app_languages": ["en", "ja", "pt-BR", "zh-Hans"],
                          "wait_seconds": 8, "relaunched": True, "restored": True}, result["language"])
        self.assertTrue((self.out / "01.png").is_file())

    def test_an_app_that_names_its_folders_with_underscores_is_matched_to_the_hyphen_spelling(self):
        # The folders Apple's own apps have in the iOS 27.2 simulator (read on 2026-12-09): en_GB.lproj, pt_BR.lproj.
        for name in ("en_GB.lproj", "es_419.lproj"):
            (self.bundle / name).mkdir()
        for language, folder in (("en-GB", "en_GB"), ("pt-BR", "pt-BR"), ("es-419", "es_419"), ("en-US", "en")):
            with self.subTest(language):
                result = self.go(self.fake(), language=language, out=self.root / f"u-{language}")
                self.assertEqual(folder, result["language"]["matched_folder"])

    def test_the_wait_comes_after_the_restart_and_before_the_shot(self):
        fake = self.fake()
        seen = []
        self.sleep.side_effect = lambda seconds: seen.append((seconds, fake.launched, [c[0][2] for c in fake.calls].count("io")))
        self.go(fake)
        self.assertEqual([(8, 1, 0)], seen)
        seen.clear()
        self.go(fake, wait=45, out=self.root / "w")
        self.assertEqual([(45, 3, 1)], seen)  # the third launch of this fake, after the first run's one shot

    def test_the_language_is_passed_in_its_standard_spelling(self):
        fake = self.fake()
        self.go(fake, language="JA-jp")
        self.assertEqual(["-AppleLanguages", "(ja-JP)", "-AppleLocale", "ja_JP"], fake.launch_args()[0])

    def test_a_language_without_a_region_passes_no_locale_unless_one_is_given(self):
        fake = self.fake()
        result = self.go(fake, language="ja")
        self.assertEqual(["-AppleLanguages", "(ja)"], fake.launch_args()[0])
        self.assertIsNone(result["language"]["locale"])
        self.assertTrue(any("--locale" in note for note in result["notes"]))
        # On a real simulator (2026-12-09), `--language en` alone kept the region's short date and currency, while the spelled-out
        # date followed the language, so the note must say both: what stays and what can change.
        [note] = [note for note in result["notes"] if "--locale" in note]
        for word in ("地域の書式", "シミュレータの設定のまま", "言語に従って"):
            self.assertIn(word, note)
        fake = self.fake()
        result = self.go(fake, language="zh-Hans", locale="zh_CN", out=self.root / "b")
        self.assertEqual(["-AppleLanguages", "(zh-Hans)", "-AppleLocale", "zh_CN"], fake.launch_args()[0])
        self.assertEqual("zh_CN", result["language"]["locale"])
        self.assertFalse(any("--locale" in note for note in result["notes"]))

    def test_a_given_locale_wins_over_the_one_made_from_the_language(self):
        fake = self.fake()
        self.go(fake, language="ja-JP", locale="en_US")
        self.assertEqual(["-AppleLanguages", "(ja-JP)", "-AppleLocale", "en_US"], fake.launch_args()[0])

    def test_the_result_says_what_changed_and_what_did_not(self):
        notes = " ".join(self.go(self.fake())["notes"])
        for word in ("再起動してから撮りました", "再起動前に開いていた画面には戻りません", "言語の指定なしで再起動し直しました", "最初に起動したときの起動引数", "シミュレータ本体の言語は変えていません"):
            self.assertIn(word, notes)
        # The relaunch drops the arguments the app was first started with, so the note never says it is back as it was.
        self.assertNotIn("元に戻っています", notes)

    def test_every_launch_stops_the_running_copy_and_none_blocks_or_writes_a_file(self):
        fake = self.fake()
        self.go(fake)
        for argv, kwargs in fake.calls:
            if argv[2] == "launch":
                self.assertEqual("--terminate-running-process", argv[3])
                self.assertEqual(30, kwargs["timeout"])
                self.assertFalse([item for item in argv if item.startswith(("--console", "--stdout", "--stderr", "--wait"))])

    def test_the_status_bar_is_tidied_around_the_restart_and_cleared_last(self):
        fake = self.fake()
        result = self.go(fake, tidy=True)
        self.assertEqual([("list", None), ("spawn", None), ("get_app_container", None), ("spawn", None), ("spawn", None),
                          ("status_bar", "list"), ("status_bar", "override"),
                          ("launch", None), ("spawn", None), ("io", None), ("launch", None), ("status_bar", "clear")], fake.subs())
        self.assertEqual({"requested": True, "changed": True, "restored": True}, result["status_bar"])

    def test_the_languages_the_app_ships_are_matched_loosely_but_never_invented(self):
        for language, folder in (("en-US", "en"), ("ja", "ja"), ("pt-BR", "pt-BR"), ("zh-Hans-CN", "zh-Hans")):
            fake = self.fake()
            with self.subTest(language):
                self.assertEqual(folder, self.go(fake, language=language, out=self.root / language)["language"]["matched_folder"])

    def test_a_language_the_app_does_not_ship_stops_everything_before_a_change(self):
        for language in ("fr", "ko-KR", "pt-PT", "zh-Hant", "de"):
            fake = self.fake()
            with self.subTest(language), self.assertRaisesRegex(ValueError, "入っていない") as caught:
                self.go(fake, language=language, tidy=True)
            self.assertEqual([("list", None), ("spawn", None), ("get_app_container", None)], fake.subs())
            self.assertFalse(self.out.exists())
            self.assertIn("en、ja、pt-BR、zh-Hans", str(caught.exception))
            self.assertNotIn("Base", str(caught.exception))
            self.assertNotIn("fr、", str(caught.exception))

    def test_an_app_with_no_language_folders_stops_too(self):
        for child in list(self.bundle.iterdir()):
            if child.suffix == ".lproj" and child.is_dir():
                child.rmdir()
        fake = self.fake()
        with self.assertRaisesRegex(ValueError, "なし"):
            self.go(fake, language="en")
        self.assertNotIn(("launch", None), fake.subs())

    def test_a_long_list_of_languages_is_cut_short(self):
        for number in range(30):
            (self.bundle / f"x{number:02d}.lproj").mkdir()
        with self.assertRaisesRegex(ValueError, "…"):
            self.go(self.fake(), language="de")

    def test_an_app_that_is_not_installed_or_not_findable_stops_before_a_change(self):
        for label, fake in (("exit code", self.fake(container_code=1)), ("no output", Fake(bundle=None)),
                            ("relative path", Fake(bundle="Sample.app")), ("not an app folder", Fake(bundle=self.root)),
                            ("missing folder", Fake(bundle=self.root / "Nope.app")),
                            ("two lines", Fake(bundle=f"{self.bundle}\n{self.bundle}")), ("a file", Fake(bundle=self.bundle / "Info.plist"))):
            with self.subTest(label), self.assertRaisesRegex(ValueError, "アプリの場所を取得できません"):
                self.go(fake)
            self.assertNotIn(("launch", None), fake.subs())
            self.assertFalse(self.out.exists())

    def test_an_unreadable_bundle_stops_before_a_change(self):
        fake = self.fake()
        with patch("device_capture.app_languages", side_effect=PermissionError("x")), self.assertRaisesRegex(ValueError, "言語フォルダを読めません"):
            self.go(fake)
        self.assertNotIn(("launch", None), fake.subs())

    def test_an_app_that_is_not_running_is_not_restarted(self):
        fake = self.fake(launchctl="1\t0\tUIKitApplication:com.example.other[0x1]\n")
        with self.assertRaisesRegex(ValueError, "起動していません"):
            self.go(fake, tidy=True)
        self.assertEqual([("list", None), ("spawn", None)], fake.subs())

    def test_a_simulator_that_is_not_running_is_not_started_for_a_language(self):
        fake = self.fake(devices=[])
        with self.assertRaisesRegex(ValueError, "起動しません"):
            self.go(fake)
        self.assertEqual([("list", None)], fake.subs())


class PutBackTests(Languages):
    def assert_put_back(self, fake, out, tidy=False):
        launches = fake.launch_args()
        self.assertEqual([], launches[-1], "the last launch is the one without a language")
        self.assertEqual(2, len(launches))
        if tidy:
            self.assertEqual(("status_bar", "clear"), fake.subs()[-1])
        self.assertFalse(out.exists())

    def test_the_app_is_started_again_after_every_kind_of_failure(self):
        cases = (("restart fails", dict(launches=[1])),
                 ("restart times out", dict(raises={"launch": subprocess.TimeoutExpired(["xcrun"], 30), "launch_on": (1,)})),
                 ("app is gone after the restart", dict(after_launch="")),
                 ("shot fails", dict(shot=1)), ("no file appears", dict(picture=None)), ("not a png", dict(picture=b"hello")),
                 ("shot times out", dict(raises={"io": subprocess.TimeoutExpired(["xcrun"], 30)})),
                 ("tool vanishes", dict(raises={"io": FileNotFoundError("x")})))
        for tidy in (False, True):
            for label, options in cases:
                fake = self.fake(**options)
                out = self.root / f"{label}-{tidy}".replace(" ", "-")
                with self.subTest(label, tidy=tidy), self.assertRaises(ValueError):
                    self.go(fake, tidy=tidy, out=out)
                self.assert_put_back(fake, out, tidy)

    def test_the_app_is_started_again_when_the_run_is_interrupted(self):
        fake = self.fake(raises={"io": KeyboardInterrupt()})
        with self.assertRaises(KeyboardInterrupt):
            self.go(fake, tidy=True)
        self.assert_put_back(fake, self.out, tidy=True)

    def test_the_wait_being_interrupted_still_starts_the_app_again(self):
        self.sleep.side_effect = KeyboardInterrupt()
        fake = self.fake()
        with self.assertRaises(KeyboardInterrupt):
            self.go(fake, tidy=True)
        self.assert_put_back(fake, self.out, tidy=True)

    def test_a_restart_that_cannot_be_undone_says_how_after_a_good_shot(self):
        cases = (dict(launches=[0, 1]), dict(raises={"launch": subprocess.TimeoutExpired(["xcrun"], 30), "launch_on": (2,)}),
                 dict(raises={"launch": FileNotFoundError("x"), "launch_on": (2,)}))
        for number, options in enumerate(cases):
            fake = self.fake(**options)
            out = self.root / f"good-{number}"
            with self.subTest(list(options)):
                result = self.go(fake, out=out)
                command = f"xcrun simctl launch --terminate-running-process {UDID} {APP}"
                self.assertEqual((False, command), (result["language"]["restored"], result["language"]["restore_command"]))
                self.assertTrue(any(command in note for note in result["notes"]))
                self.assertTrue((out / "01.png").is_file())

    def test_a_restart_that_cannot_be_undone_says_how_after_a_failed_shot(self):
        command = f"xcrun simctl launch --terminate-running-process {UDID} {APP}"
        with self.assertRaisesRegex(ValueError, re.escape(command)):
            self.go(self.fake(launches=[0, 1], shot=1))

    def test_both_commands_are_named_when_neither_the_app_nor_the_status_bar_comes_back(self):
        app = f"xcrun simctl launch --terminate-running-process {UDID} {APP}"
        bar = f"xcrun simctl status_bar {UDID} clear"
        with self.assertRaises(ValueError) as caught:
            self.go(self.fake(launches=[0, 1], clear=1, shot=1), tidy=True)
        self.assertIn(app, str(caught.exception))
        self.assertIn(bar, str(caught.exception))
        result = self.go(self.fake(launches=[0, 1], clear=1), tidy=True, out=self.root / "ok")
        self.assertEqual((False, False), (result["language"]["restored"], result["status_bar"]["restored"]))
        self.assertIn(app, " ".join(result["notes"]))
        self.assertIn(bar, " ".join(result["notes"]))

    def test_the_status_bar_is_cleared_even_when_putting_the_app_back_is_interrupted(self):
        fake = self.fake(raises={"launch": KeyboardInterrupt(), "launch_on": (2,)})
        with self.assertRaises(KeyboardInterrupt):
            self.go(fake, tidy=True)
        self.assertEqual(("status_bar", "clear"), fake.subs()[-1])

    def test_nothing_is_started_again_when_nothing_was_stopped(self):
        fake = self.fake()
        with self.assertRaises(ValueError):
            self.go(fake, language="fr")
        self.assertEqual([], fake.launch_args())


class LanguageCommandTests(Languages):
    def call(self, **kwargs):
        options = {"device_action": "shot", "device": UDID, "out": str(self.out), "app": APP, "clean_status_bar": False,
                   "language": "ja-JP", "relaunch": True, "locale": None, "wait": None, "open_url": None, "open_wait": None}
        with database(self.workspace) as db:
            return execute(self.workspace, db, argparse.Namespace(command="device-capture", **{**options, **kwargs}))

    def test_the_command_passes_the_options_on_and_saves_nothing_in_storegate(self):
        def counts():
            with database(self.workspace) as db:
                return {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        before = counts()
        fake = self.fake()
        with patch("device_capture.subprocess.run", fake):
            taken = self.call(wait=7, locale="ja_JP", clean_status_bar=True)["device_capture"]
        self.assertEqual(["-AppleLanguages", "(ja-JP)", "-AppleLocale", "ja_JP"], fake.launch_args()[0])
        self.assertEqual((7, True), (taken["language"]["wait_seconds"], taken["language"]["restored"]))
        self.sleep.assert_called_with(7)
        self.assertEqual(before, counts())

    def test_the_command_refuses_a_language_without_the_two_flags(self):
        for options in ({"relaunch": False}, {"app": None}):
            fake = self.fake()
            with self.subTest(options), patch("device_capture.subprocess.run", fake), self.assertRaisesRegex(ValueError, "--relaunch"):
                self.call(**options)
            self.assertEqual([], fake.calls)


TWO = ["ja-JP", "en-US"]


class ManyOptionTests(Languages):
    """Several --language values: every check happens before anything is called."""
    def refused(self, pattern, **kwargs):
        fake = self.fake()
        with self.assertRaisesRegex(ValueError, pattern):
            self.run_shot(fake, **{"app": APP, "relaunch": True, **kwargs})
        self.assertEqual([], fake.calls)
        self.assertFalse(self.out.exists())

    def test_the_same_language_twice_is_refused_however_it_is_spelled(self):
        for languages in (["ja-JP", "ja-jp"], ["ja", "ja"], ["en-US", "ja", "EN-us"], ["zh-hans", "zh-Hans"]):
            with self.subTest(languages):
                self.refused("重複", language=languages)

    def test_one_bad_tag_among_good_ones_refuses_all(self):
        for languages in (["ja-JP", "japanese"], ["ja", "en;id"], ["ja", ""], ["ja", "--console"], ["ja", 5], ["ja", None], [5]):
            with self.subTest(languages):
                self.refused("言語の形", language=languages)

    def test_a_locale_needs_one_language_and_a_list_of_one_still_takes_it(self):
        self.refused("--locale", language=["ja", "en"], locale="ja_JP")
        self.refused("--locale", language=["ja-JP", "en-US"], locale="ja_JP")
        plan = device_capture.check_language_options(["ja"], True, "ja_JP", None, APP)
        self.assertEqual([{"language": "ja", "locale": "ja_JP"}], plan["items"])

    def test_a_run_has_a_limit_on_the_languages(self):
        ten = [f"a{letter}" for letter in "abcdefghij"]
        self.assertEqual(10, len(device_capture.check_language_options(ten, True, None, None, APP)["items"]))
        self.refused("10個まで", language=ten + ["ak"])

    def test_the_restart_still_needs_the_app_and_the_word_relaunch(self):
        self.refused("--relaunch", language=TWO, relaunch=False)
        self.refused("--app", language=TWO, app=None)

    def test_an_empty_list_means_no_language_and_a_plain_text_is_one_language(self):
        fake = self.fake()
        result = self.run_shot(fake, app=APP, language=[], out=self.root / "plain")
        self.assertNotIn("language", result)
        self.assertEqual([("list", None), ("spawn", None), ("io", None)], fake.subs())
        self.refused("--language", language=[], relaunch=True)
        plan = device_capture.check_language_options("ja-JP", True, None, None, APP)
        self.assertEqual([{"language": "ja-JP", "locale": "ja_JP"}], plan["items"])

    def test_a_locale_is_made_for_each_language_that_names_a_region_and_for_no_other(self):
        plan = device_capture.check_language_options(["ja", "en-US", "zh-Hans", "pt-br"], True, None, None, APP)
        self.assertEqual([None, "en_US", None, "pt_BR"], [item["locale"] for item in plan["items"]])
        self.assertEqual(["ja", "en-US", "zh-Hans", "pt-BR"], [item["language"] for item in plan["items"]])


class ManyShotTests(Languages):
    def test_each_language_is_restarted_waited_for_and_shot_in_turn_and_the_app_is_started_again_once(self):
        fake = self.fake()
        result = self.go(fake, language=TWO)
        self.assertEqual([("list", None), ("spawn", None), ("get_app_container", None), ("spawn", None), ("spawn", None),
                          ("launch", None), ("spawn", None), ("io", None),
                          ("launch", None), ("spawn", None), ("io", None),
                          ("launch", None)], fake.subs())
        self.assertEqual([["-AppleLanguages", "(ja-JP)", "-AppleLocale", "ja_JP"],
                          ["-AppleLanguages", "(en-US)", "-AppleLocale", "en_US"], []], fake.launch_args())
        self.assertTrue((self.out / "ja-JP" / "01.png").is_file())
        self.assertTrue((self.out / "en-US" / "01.png").is_file())
        self.assertEqual([], sorted(child.name for child in self.out.iterdir() if child.is_file()))
        self.assertEqual(["ja-JP", "en-US"], [file["language"] for file in result["files"]])
        shown = self.out.resolve()  # the result names the folder as it resolves (/var is /private/var on a Mac)
        self.assertEqual([str(shown / "ja-JP" / "01.png"), str(shown / "en-US" / "01.png")], [file["path"] for file in result["files"]])

    def test_the_installed_app_is_read_once_for_all_languages(self):
        fake = self.fake()
        self.go(fake, language=TWO)
        self.assertEqual(1, [name for name, _ in fake.subs()].count("get_app_container"))

    def test_the_wait_comes_after_each_restart_and_before_each_shot(self):
        fake = self.fake()
        seen = []
        self.sleep.side_effect = lambda seconds: seen.append((seconds, fake.launched, fake.shots))
        self.go(fake, language=TWO, wait=5)
        self.assertEqual([(5, 1, 0), (5, 2, 1)], seen)

    def test_the_status_bar_is_tidied_once_before_all_and_cleared_once_after_all(self):
        fake = self.fake()
        result = self.go(fake, language=TWO, tidy=True)
        subs = fake.subs()
        self.assertEqual(1, subs.count(("status_bar", "override")))
        self.assertEqual(1, subs.count(("status_bar", "clear")))
        self.assertEqual(("status_bar", "clear"), subs[-1])
        self.assertLess(subs.index(("status_bar", "override")), subs.index(("launch", None)))
        self.assertEqual({"requested": True, "changed": True, "restored": True}, result["status_bar"])

    def test_the_result_has_one_entry_per_language_and_one_restore(self):
        result = self.go(self.fake(), language=["ja-JP", "en"])
        self.assertNotIn("file", result)
        self.assertNotIn("language", result)
        self.assertEqual({"items": [{"requested": "ja-JP", "locale": "ja_JP", "matched_folder": "ja"},
                                    {"requested": "en", "locale": None, "matched_folder": "en"}],
                          "app_languages": ["en", "ja", "pt-BR", "zh-Hans"], "wait_seconds": 8, "relaunched": True, "restored": True,
                          "identical": [["ja-JP", "en"]]}, result["languages"])
        self.assertIn("size", result)
        notes = " ".join(result["notes"])
        for word in ("「ja-JP」、「en」の順に", "再起動前に開いていた画面には戻りません", "1回だけ再起動し直しました", "シミュレータ本体の言語は変えていません"):
            self.assertIn(word, notes)

    def test_a_language_that_names_no_region_gets_no_locale_and_the_result_says_so(self):
        fake = self.fake()
        result = self.go(fake, language=["ja", "en-US"])
        self.assertEqual([["-AppleLanguages", "(ja)"], ["-AppleLanguages", "(en-US)", "-AppleLocale", "en_US"], []], fake.launch_args())
        note = [note for note in result["notes"] if "--locale" in note]
        self.assertEqual(1, len(note))
        self.assertIn("ja", note[0])
        self.assertNotIn("en-US", note[0])
        for word in ("地域の書式", "シミュレータの設定のまま", "言語に従って"):
            self.assertIn(word, note[0])

    def test_the_languages_are_matched_to_the_folders_the_app_ships_each_on_its_own(self):
        result = self.go(self.fake(), language=["en-US", "zh-Hans-CN", "pt-BR"])
        self.assertEqual(["en", "zh-Hans", "pt-BR"], [item["matched_folder"] for item in result["languages"]["items"]])

    def test_every_language_the_app_does_not_ship_is_named_before_anything_changes(self):
        for languages, named, left_out in ((["ja", "fr"], ["fr"], ["ja"]), (["fr", "ko-KR", "ja"], ["fr", "ko-KR"], ["ja"]),
                                           (["de", "fr"], ["de", "fr"], [])):
            fake = self.fake()
            with self.subTest(languages), self.assertRaisesRegex(ValueError, "入っていない") as caught:
                self.go(fake, language=languages, tidy=True)
            text = str(caught.exception)
            for language in named:
                self.assertIn(f"「{language}」", text)
            for language in left_out:
                self.assertNotIn(f"「{language}」", text)
            self.assertIn("en、ja、pt-BR、zh-Hans", text)
            self.assertEqual([("list", None), ("spawn", None), ("get_app_container", None)], fake.subs())
            self.assertFalse(self.out.exists())

    def test_two_languages_that_one_folder_serves_are_told_apart_in_a_note(self):
        result = self.go(self.fake(), language=["en-US", "en-GB", "ja"])
        notes = [note for note in result["notes"] if "同じ言語フォルダ" in note]
        self.assertEqual(1, len(notes))
        self.assertIn("「en-US」、「en-GB」", notes[0])
        self.assertIn("「en」", notes[0])
        self.assertEqual([], [note for note in self.go(self.fake(), language=TWO, out=self.root / "again")["notes"] if "同じ言語フォルダ" in note])

    def test_pictures_that_are_the_same_in_different_languages_are_warned_about_and_kept(self):
        result = self.go(self.fake(), language=TWO)
        self.assertEqual([TWO], result["languages"]["identical"])
        self.assertTrue(any("同じ画像" in note and "効いていない" in note for note in result["notes"]))
        self.assertTrue((self.out / "ja-JP" / "01.png").is_file() and (self.out / "en-US" / "01.png").is_file())

    def test_pictures_that_differ_raise_no_warning(self):
        fake = self.fake(pictures=[png(*IPHONE_LARGE, color=2), png(*IPHONE_LARGE, color=6)])
        result = self.go(fake, language=TWO)
        self.assertNotIn("identical", result["languages"])
        self.assertFalse(any("同じ画像" in note for note in result["notes"]))

    def test_only_the_pictures_of_this_run_are_compared(self):
        (self.out / "ja-JP").mkdir(parents=True)
        (self.out / "ja-JP" / "01.png").write_bytes(png(*IPHONE_LARGE))
        fake = self.fake(pictures=[png(*IPHONE_LARGE, color=2), png(*IPHONE_LARGE, color=6)])
        self.assertNotIn("identical", self.go(fake, language=TWO)["languages"])

    def test_a_size_that_changes_between_languages_is_noted_and_the_first_one_is_judged(self):
        fake = self.fake(pictures=[png(*IPHONE_LARGE), png(1179, 2556)])
        result = self.go(fake, language=TWO)
        self.assertTrue(any("寸法が言語ごとに違います" in note for note in result["notes"]))
        self.assertEqual([IPHONE_LARGE, (1179, 2556)], [(file["width"], file["height"]) for file in result["files"]])
        self.assertEqual("listed", result["size"]["state"])

    def test_a_list_of_one_language_gives_the_same_result_as_one_language_in_the_old_way(self):
        first = self.go(self.fake(), language="ja-JP", out=self.root / "a")
        second = self.go(self.fake(), language=["ja-JP"], out=self.root / "b")
        for result, folder in ((first, "a"), (second, "b")):
            result["file"]["path"] = result["file"]["path"].replace(str((self.root / folder).resolve()), "OUT")
        self.assertEqual(first, second)
        self.assertEqual({"device", "app", "file", "size", "status_bar", "notes", "language"}, set(second) - {"system_language"})
        self.assertTrue((self.root / "b" / "01.png").is_file())
        self.assertFalse((self.root / "b" / "ja-JP").exists())

    def test_every_launch_of_a_run_stops_the_running_copy_and_none_blocks(self):
        fake = self.fake()
        self.go(fake, language=TWO)
        launches = [(argv, kwargs) for argv, kwargs in fake.calls if argv[2] == "launch"]
        self.assertEqual(3, len(launches))
        for argv, kwargs in launches:
            self.assertEqual("--terminate-running-process", argv[3])
            self.assertEqual(30, kwargs["timeout"])
            self.assertFalse([item for item in argv if item.startswith(("--console", "--stdout", "--stderr", "--wait"))])

    def test_a_device_or_an_app_that_is_not_running_is_left_alone_for_several_languages_too(self):
        fake = self.fake(devices=[])
        with self.assertRaisesRegex(ValueError, "起動しません"):
            self.go(fake, language=TWO)
        self.assertEqual([("list", None)], fake.subs())
        fake = self.fake(launchctl="1\t0\tUIKitApplication:com.example.other[0x1]\n")
        with self.assertRaisesRegex(ValueError, "起動していません"):
            self.go(fake, language=TWO)
        self.assertNotIn(("launch", None), fake.subs())


class ManyFolderTests(Languages):
    def refused(self, pattern):
        fake = self.fake()
        with self.assertRaisesRegex(ValueError, pattern):
            self.go(fake, language=TWO)
        self.assertEqual([], fake.calls)

    def test_a_language_folder_that_is_a_link_is_refused_before_anything_is_called(self):
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        self.out.mkdir()
        (self.out / "en-US").symlink_to(elsewhere)
        self.refused("リンク")
        self.assertEqual([], list(elsewhere.iterdir()))

    def test_a_link_into_a_store_pack_is_refused_too(self):
        pack = self.root / "07_submission"
        pack.mkdir()
        self.out.mkdir()
        (self.out / "ja-JP").symlink_to(pack)
        self.refused("リンク")
        self.assertEqual([], list(pack.iterdir()))

    def test_a_file_with_the_name_of_a_language_is_refused(self):
        self.out.mkdir()
        (self.out / "en-US").write_text("a file")
        self.refused("フォルダではありません")
        self.assertEqual("a file", (self.out / "en-US").read_text())

    def test_a_full_language_folder_is_refused_before_anything_is_changed(self):
        (self.out / "ja-JP").mkdir(parents=True)
        for number in range(1, 100):
            (self.out / "ja-JP" / f"{number:02d}.png").write_bytes(b"x")
        self.refused("99枚")

    def test_pictures_already_there_are_never_replaced_and_each_folder_counts_on_its_own(self):
        (self.out / "ja-JP").mkdir(parents=True)
        (self.out / "ja-JP" / "01.png").write_bytes(b"old one")
        (self.out / "ja-JP" / "02.png").write_bytes(b"old two")
        result = self.go(self.fake(), language=TWO)
        self.assertEqual(["03.png", "01.png"], [file["name"] for file in result["files"]])
        self.assertEqual((b"old one", b"old two"), ((self.out / "ja-JP" / "01.png").read_bytes(), (self.out / "ja-JP" / "02.png").read_bytes()))
        self.assertEqual(["01.png", "02.png", "03.png"], sorted(child.name for child in (self.out / "ja-JP").iterdir()))

    def test_a_run_twice_adds_a_second_picture_to_each_language(self):
        self.go(self.fake(), language=TWO)
        result = self.go(self.fake(), language=TWO)
        self.assertEqual(["02.png", "02.png"], [file["name"] for file in result["files"]])

    def test_the_output_folder_stays_outside_the_workspace_the_playbook_and_the_packs_for_several_languages_too(self):
        for out in (self.workspace / "shots", self.playbook / "shots", self.root / "07_submission" / "x"):
            fake = self.fake()
            with self.subTest(out), self.assertRaises(ValueError):
                self.go(fake, language=TWO, out=out)
            self.assertEqual([], fake.calls)


class ManyPutBackTests(Languages):
    SECOND = (("restart fails", dict(launches=[0, 1])),
              ("restart times out", dict(raises={"launch": subprocess.TimeoutExpired(["xcrun"], 30), "launch_on": (2,)})),
              ("app is gone after the restart", dict(gone_after=2)),
              ("shot fails", dict(io_codes=[0, 1])), ("no file appears", dict(pictures=[png(*IPHONE_LARGE), None])),
              ("not a png", dict(pictures=[png(*IPHONE_LARGE), b"hello"])),
              ("shot times out", dict(raises={"io": subprocess.TimeoutExpired(["xcrun"], 30), "io_on": (2,)})),
              ("tool vanishes", dict(raises={"io": FileNotFoundError("x"), "io_on": (2,)})))
    FIRST = (("restart fails", dict(launches=[1])),
             ("restart times out", dict(raises={"launch": subprocess.TimeoutExpired(["xcrun"], 30), "launch_on": (1,)})),
             ("app is gone after the restart", dict(gone_after=1)),
             ("shot fails", dict(io_codes=[1])), ("no file appears", dict(pictures=[None])), ("not a png", dict(pictures=[b"hello"])),
             ("shot times out", dict(raises={"io": subprocess.TimeoutExpired(["xcrun"], 30), "io_on": (1,)})),
             ("tool vanishes", dict(raises={"io": FileNotFoundError("x"), "io_on": (1,)})))

    def assert_started_again_once(self, fake, restarts, tidy):
        launches = fake.launch_args()
        self.assertEqual(restarts + 1, len(launches), "one launch per language tried and exactly one to start the app again")
        self.assertEqual([], launches[-1])
        self.assertTrue(all(launch for launch in launches[:-1]))
        if tidy:
            self.assertEqual(("status_bar", "clear"), fake.subs()[-1])
            self.assertEqual(1, fake.subs().count(("status_bar", "clear")))

    def test_a_failure_in_the_second_language_keeps_the_first_picture_and_says_so(self):
        for tidy in (False, True):
            for label, options in self.SECOND:
                fake = self.fake(**options)
                out = self.root / f"s-{label}-{tidy}".replace(" ", "-")
                with self.subTest(label, tidy=tidy), self.assertRaises(ValueError) as caught:
                    self.go(fake, language=TWO, tidy=tidy, out=out)
                first = out / "ja-JP" / "01.png"
                self.assertTrue(first.is_file())
                self.assertFalse((out / "en-US").exists())
                self.assertEqual([], list(out.rglob("*.part")))
                text = str(caught.exception)
                self.assertIn("言語「en-US」の撮影で止まりました", text)
                self.assertIn(f"削除せずに残してあります: {first.resolve()}", text)
                self.assert_started_again_once(fake, 2, tidy)

    def test_a_failure_in_the_first_language_leaves_no_folder_behind(self):
        for tidy in (False, True):
            for label, options in self.FIRST:
                fake = self.fake(**options)
                out = self.root / f"f-{label}-{tidy}".replace(" ", "-")
                with self.subTest(label, tidy=tidy), self.assertRaises(ValueError) as caught:
                    self.go(fake, language=TWO, tidy=tidy, out=out)
                self.assertFalse(out.exists())
                self.assertIn("言語「ja-JP」の撮影で止まりました", str(caught.exception))
                self.assertNotIn("残してあります", str(caught.exception))
                self.assert_started_again_once(fake, 1, tidy)

    def test_an_out_folder_that_already_existed_is_left_as_it_was_when_the_first_language_fails(self):
        self.out.mkdir()
        (self.out / "keep.txt").write_text("mine")
        with self.assertRaises(ValueError):
            self.go(self.fake(io_codes=[1]), language=TWO)
        self.assertEqual(["keep.txt"], [child.name for child in self.out.iterdir()])

    def test_an_interrupt_in_the_second_language_keeps_the_first_picture_and_starts_the_app_again(self):
        fake = self.fake(raises={"io": KeyboardInterrupt(), "io_on": (2,)})
        with self.assertRaises(KeyboardInterrupt):
            self.go(fake, language=TWO, tidy=True)
        self.assertTrue((self.out / "ja-JP" / "01.png").is_file())
        self.assertFalse((self.out / "en-US").exists())
        self.assert_started_again_once(fake, 2, True)

    def test_an_interrupt_during_the_wait_of_the_second_language_starts_the_app_again_too(self):
        self.sleep.side_effect = [None, KeyboardInterrupt()]
        fake = self.fake()
        with self.assertRaises(KeyboardInterrupt):
            self.go(fake, language=TWO, tidy=True)
        self.assertTrue((self.out / "ja-JP" / "01.png").is_file())
        self.assert_started_again_once(fake, 2, True)

    def test_an_interrupt_before_the_first_picture_leaves_no_folder(self):
        fake = self.fake(raises={"io": KeyboardInterrupt(), "io_on": (1,)})
        with self.assertRaises(KeyboardInterrupt):
            self.go(fake, language=TWO)
        self.assertFalse(self.out.exists())
        self.assert_started_again_once(fake, 1, False)

    def test_an_app_that_cannot_be_started_again_says_how_after_good_shots(self):
        for number, options in enumerate((dict(launches=[0, 0, 1]), dict(raises={"launch": subprocess.TimeoutExpired(["xcrun"], 30), "launch_on": (3,)}),
                                          dict(raises={"launch": FileNotFoundError("x"), "launch_on": (3,)}))):
            fake = self.fake(**options)
            out = self.root / f"good-{number}"
            with self.subTest(list(options)):
                result = self.go(fake, language=TWO, out=out)
                command = f"xcrun simctl launch --terminate-running-process {UDID} {APP}"
                self.assertEqual((False, command), (result["languages"]["restored"], result["languages"]["restore_command"]))
                self.assertTrue(any(command in note for note in result["notes"]))
                self.assertEqual(2, len(result["files"]))

    def test_both_the_kept_pictures_and_the_way_back_are_named_when_a_failure_cannot_be_undone(self):
        app = f"xcrun simctl launch --terminate-running-process {UDID} {APP}"
        bar = f"xcrun simctl status_bar {UDID} clear"
        with self.assertRaises(ValueError) as caught:
            self.go(self.fake(launches=[0, 0, 1], clear=1, io_codes=[0, 1]), language=TWO, tidy=True)
        text = str(caught.exception)
        for part in (app, bar, str((self.out / "ja-JP" / "01.png").resolve()), "言語「en-US」"):
            self.assertIn(part, text)

    def test_the_status_bar_is_cleared_even_when_starting_the_app_again_is_interrupted(self):
        fake = self.fake(raises={"launch": KeyboardInterrupt(), "launch_on": (3,)})
        with self.assertRaises(KeyboardInterrupt):
            self.go(fake, language=TWO, tidy=True)
        self.assertEqual(("status_bar", "clear"), fake.subs()[-1])

    def test_nothing_is_started_again_when_the_run_stops_before_any_restart(self):
        fake = self.fake()
        with self.assertRaises(ValueError):
            self.go(fake, language=["ja", "fr"], tidy=True)
        self.assertEqual([], fake.launch_args())
        self.assertNotIn(("status_bar", "override"), fake.subs())


class ManyCommandTests(Languages):
    def call(self, **kwargs):
        options = {"device_action": "shot", "device": UDID, "out": str(self.out), "app": APP, "clean_status_bar": False,
                   "language": TWO, "relaunch": True, "locale": None, "wait": None, "open_url": None, "open_wait": None}
        with database(self.workspace) as db:
            return execute(self.workspace, db, argparse.Namespace(command="device-capture", **{**options, **kwargs}))

    def test_the_command_passes_every_language_on_and_saves_nothing_in_storegate(self):
        def counts():
            with database(self.workspace) as db:
                return {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        before = counts()
        fake = self.fake()
        with patch("device_capture.subprocess.run", fake):
            taken = self.call(wait=7, clean_status_bar=True)["device_capture"]
        self.assertEqual(2, len(taken["files"]))
        self.assertEqual((7, True), (taken["languages"]["wait_seconds"], taken["languages"]["restored"]))
        self.assertEqual(before, counts())

    def test_the_command_refuses_a_repeated_language_and_a_locale_with_several(self):
        for options, pattern in (({"language": ["ja", "ja"]}, "重複"), ({"locale": "ja_JP"}, "--locale"), ({"relaunch": False}, "--relaunch")):
            fake = self.fake()
            with self.subTest(options), patch("device_capture.subprocess.run", fake), self.assertRaisesRegex(ValueError, pattern):
                self.call(**options)
            self.assertEqual([], fake.calls)

class DeclaredLanguageTests(Languages):
    """An app whose Info.plist declares languages in CFBundleLocalizations. ImageCrate, in the iOS 27.2 simulator (read on
    2026-12-09), has only Base.lproj and declares en and ja; it switched to English with `-AppleLanguages (en)`."""
    def write_plist(self, data, fmt=plistlib.FMT_XML):
        plist = self.bundle / "Info.plist"
        plist.unlink()
        plist.write_bytes(plistlib.dumps(data, fmt=fmt))

    def only_declared(self, entries, folders=()):
        for child in list(self.bundle.iterdir()):
            if child.suffix == ".lproj" and child.is_dir():
                child.rmdir()
        (self.bundle / "Base.lproj").mkdir()
        for name in folders:
            (self.bundle / f"{name}.lproj").mkdir()
        self.write_plist({"CFBundleLocalizations": entries})

    def test_an_app_with_only_base_and_a_declaration_is_shot_in_the_declared_language(self):
        self.only_declared(["en", "ja"])
        fake = self.fake()
        result = self.go(fake, language="en")
        self.assertEqual({"requested": "en", "locale": None, "matched_folder": None, "matched_declaration": "en",
                          "app_languages": ["en", "ja"], "wait_seconds": 8, "relaunched": True, "restored": True}, result["language"])
        self.assertEqual([["-AppleLanguages", "(en)"], []], fake.launch_args())
        notes = [note for note in result["notes"] if "CFBundleLocalizations" in note]
        self.assertEqual(1, len(notes))
        self.assertIn("「en」", notes[0])
        self.assertIn("撮った画像で確かめてください", notes[0])

    def test_a_region_falls_back_to_the_declared_language(self):
        self.only_declared(["en", "ja"])
        result = self.go(self.fake(), language="en-US")
        self.assertEqual((None, "en", "en_US"), (result["language"]["matched_folder"], result["language"]["matched_declaration"],
                                                 result["language"]["locale"]))

    def test_a_declared_tag_is_matched_whatever_its_case_and_separator(self):
        self.only_declared(["pt_BR", "ZH-hans", "en_GB"])
        for language, declared in (("pt-BR", "pt-BR"), ("zh-Hans", "zh-Hans"), ("en-GB", "en-GB")):
            with self.subTest(language):
                result = self.go(self.fake(), language=language, out=self.root / language)
                self.assertEqual((None, declared), (result["language"]["matched_folder"], result["language"]["matched_declaration"]))

    def test_a_folder_wins_over_a_declaration_and_says_nothing_about_one(self):
        self.write_plist({"CFBundleLocalizations": ["en", "fr", "pt-BR"]})
        for language, folder in (("en", "en"), ("pt-BR", "pt-BR")):
            with self.subTest(language):
                result = self.go(self.fake(), language=language, out=self.root / language)
                self.assertEqual({"requested": language, "locale": device_capture.default_locale(language), "matched_folder": folder,
                                  "app_languages": ["en", "fr", "ja", "pt-BR", "zh-Hans"], "wait_seconds": 8, "relaunched": True,
                                  "restored": True}, result["language"])
                self.assertEqual([], [note for note in result["notes"] if "CFBundleLocalizations" in note])

    def test_a_folder_written_with_an_underscore_is_still_the_folder_when_the_declaration_uses_a_hyphen(self):
        self.only_declared(["pt-BR"], folders=["pt_BR"])
        result = self.go(self.fake(), language="pt-BR")
        self.assertEqual("pt_BR", result["language"]["matched_folder"])
        self.assertNotIn("matched_declaration", result["language"])

    def test_a_language_only_the_declaration_has_is_told_apart_from_one_a_folder_has(self):
        self.write_plist({"CFBundleLocalizations": ["en", "fr"]})
        result = self.go(self.fake(), language=["ja-JP", "fr", "en-US"])
        self.assertEqual([{"requested": "ja-JP", "locale": "ja_JP", "matched_folder": "ja"},
                          {"requested": "fr", "locale": None, "matched_folder": None, "matched_declaration": "fr"},
                          {"requested": "en-US", "locale": "en_US", "matched_folder": "en"}], result["languages"]["items"])
        notes = [note for note in result["notes"] if "CFBundleLocalizations" in note]
        self.assertEqual(1, len(notes))
        self.assertIn("「fr」", notes[0])
        self.assertNotIn("「ja-JP」", notes[0])
        self.assertNotIn("「en-US」", notes[0])

    def test_two_languages_that_one_declaration_serves_are_told_apart_in_a_note(self):
        self.only_declared(["en", "ja"])
        result = self.go(self.fake(), language=["en-US", "en-GB"])
        same = [note for note in result["notes"] if "同じ" in note and "表示されるため" in note]
        self.assertEqual(1, len(same))
        self.assertIn("同じ宣言「en」", same[0])
        self.assertNotIn("同じ言語フォルダ", same[0])

    def test_a_language_neither_has_is_refused_with_both_lists(self):
        self.write_plist({"CFBundleLocalizations": ["fr", "es"]})
        fake = self.fake()
        with self.assertRaises(ValueError) as caught:
            self.go(fake, language="de")
        text = str(caught.exception)
        self.assertIn("「de」", text)
        self.assertIn("CFBundleLocalizations", text)
        self.assertIn("en、es、fr、ja、pt-BR、zh-Hans", text)
        self.assertNotIn(("launch", None), fake.subs())
        self.assertFalse(self.out.exists())

    def test_an_app_with_neither_is_refused(self):
        self.only_declared([])
        fake = self.fake()
        with self.assertRaisesRegex(ValueError, "なし"):
            self.go(fake, language="en")
        self.assertNotIn(("launch", None), fake.subs())

    def test_only_entries_that_are_a_language_are_taken(self):
        self.write_plist({"CFBundleLocalizations": ["*", "Base", "english", "ja-JP-x", "en;id", "", " en", 5, True, ["en"], {"en": 1},
                                                    "en", "ja_JP", "zh_hans", "es-419", "EN"]})
        self.assertEqual(["en", "es-419", "ja-JP", "zh-Hans"], device_capture.declared_languages(self.bundle))

    def test_only_the_first_entries_are_read(self):
        entries = ["xx"] * device_capture.DECLARED_LIMIT + ["en"]
        self.write_plist({"CFBundleLocalizations": entries})
        self.assertEqual(["xx"], device_capture.declared_languages(self.bundle))

    def test_a_binary_info_plist_is_read_too(self):
        self.write_plist({"CFBundleLocalizations": ["en", "ja"]}, fmt=plistlib.FMT_BINARY)
        self.assertEqual(["en", "ja"], device_capture.declared_languages(self.bundle))

    def test_an_info_plist_that_cannot_be_used_gives_no_language_and_the_folders_decide(self):
        plist = self.bundle / "Info.plist"
        outside = self.root / "elsewhere.plist"
        outside.write_bytes(plistlib.dumps({"CFBundleLocalizations": ["en"]}))
        cases = {
            "not a plist": lambda: plist.write_bytes(b"x"),
            "truncated xml": lambda: plist.write_bytes(plistlib.dumps({"CFBundleLocalizations": ["en"]})[:60]),
            "truncated binary": lambda: plist.write_bytes(plistlib.dumps({"CFBundleLocalizations": ["en"]}, fmt=plistlib.FMT_BINARY)[:12]),
            "an array": lambda: plist.write_bytes(plistlib.dumps(["en"])),
            "a string": lambda: plist.write_bytes(plistlib.dumps({"CFBundleLocalizations": "en"})),
            "a dict": lambda: plist.write_bytes(plistlib.dumps({"CFBundleLocalizations": {"en": 1}})),
            "no key": lambda: plist.write_bytes(plistlib.dumps({"CFBundleName": "x"})),
            "too large": lambda: plist.write_bytes(plistlib.dumps({"CFBundleLocalizations": ["en"]}) + b" " * device_capture.PLIST_LIMIT),
            "a link": lambda: plist.symlink_to(outside),
            "a folder": lambda: plist.mkdir(),
            "missing": lambda: None,
        }
        for label, make in cases.items():
            with self.subTest(label):
                if plist.is_symlink() or plist.is_file():
                    plist.unlink()
                elif plist.is_dir():
                    plist.rmdir()
                make()
                self.assertEqual([], device_capture.declared_languages(self.bundle))
                result = self.go(self.fake(), language="ja", out=self.root / label.replace(" ", "-"))
                self.assertEqual("ja", result["language"]["matched_folder"])
                self.assertEqual(["en", "ja", "pt-BR", "zh-Hans"], result["language"]["app_languages"])

    def test_an_info_plist_of_exactly_the_limit_is_read_and_one_byte_more_is_not(self):
        body = plistlib.dumps({"CFBundleLocalizations": ["en"]})
        plist = self.bundle / "Info.plist"
        for extra, expected in ((0, ["en"]), (1, [])):
            with self.subTest(extra):
                plist.write_bytes(body + b" " * (device_capture.PLIST_LIMIT - len(body) + extra))
                self.assertEqual(expected, device_capture.declared_languages(self.bundle))

    def test_the_declared_languages_are_listed_in_the_result_with_the_folders(self):
        self.write_plist({"CFBundleLocalizations": ["fr", "en"]})
        result = self.go(self.fake(), language="fr")
        self.assertEqual(["en", "fr", "ja", "pt-BR", "zh-Hans"], result["language"]["app_languages"])


LINK = "myapp://screen/2"
SECRET_LINK = "myapp://screen/2?token=SECRET123#frag-SECRET456"


class OpenUrlTextTests(unittest.TestCase):
    """The shape of a link, judged before it is given to simctl. A letter always comes first, so it is never read as an option."""
    def test_a_link_with_a_scheme_in_front_of_a_colon_is_accepted(self):
        for good in (LINK, "prefs:root=General", "App-prefs:General", "a:b", "x+y.z-1://p", "MyApp://X", "myapp://a/b?c=1&d=%E3%81%82#e",
                     "myapp:" + "a" * (device_capture.OPEN_URL_LIMIT - len("myapp:")), "a" * 32 + ":x", "myapp://[::1]/{}|^`\\\\"):
            with self.subTest(good[:40]):
                self.assertIsNone(device_capture.open_url_problem(good))
                self.assertTrue(device_capture.valid_open_url(good))

    def test_anything_else_is_refused_with_a_reason(self):
        long = "myapp:" + "a" * (device_capture.OPEN_URL_LIMIT - len("myapp:") + 1)
        cases = ((None, "指定"), (5, "指定"), ("", "指定"), ("myapp", "スキーム"), ("myapp:", "スキーム"), (":x", "スキーム"), ("1app://x", "スキーム"),
                 ("-app://x", "スキーム"), ("--help", "スキーム"), ("my_app://x", "スキーム"), ("a" * 33 + ":x", "スキーム"),
                 ("my app://x", "空白"), ("myapp://a b", "空白"), (" myapp://x", "空白"), ("myapp://x ", "空白"), ("myapp://a\nb", "空白"),
                 ("myapp://a\tb", "空白"), ("myapp://a\0b", "空白"), ("myapp://a\x7fb", "空白"), ("myapp://日本語", "ASCII"),
                 ("myapp://x\u3000", "空白"), ("myapp://é", "ASCII"), (long, "長すぎ"),
                 ("http://example.com", "http"), ("HTTPS://example.com", "https"), ("file:///etc/passwd", "file"), ("ftp://x", "ftp"),
                 ("data:text/html,x", "data"), ("javascript:alert(1)", "javascript"), ("about:blank", "about"), ("blob:x", "blob"))
        for value, word in cases:
            with self.subTest(repr(value)[:40]):
                problem = device_capture.open_url_problem(value)
                self.assertIsNotNone(problem)
                self.assertIn(word, problem)
                self.assertFalse(device_capture.valid_open_url(value))

    def test_the_limits_are_exactly_these(self):
        self.assertEqual(2048, device_capture.OPEN_URL_LIMIT)
        self.assertEqual(("http", "https", "file", "ftp", "data", "javascript", "about", "blob"), device_capture.WEB_SCHEMES)

    def test_the_query_and_the_fragment_are_never_shown(self):
        self.assertEqual(("myapp://a", False), device_capture.public_url("myapp://a"))
        self.assertEqual(("myapp://a", True), device_capture.public_url("myapp://a?x=1"))
        self.assertEqual(("myapp://a", True), device_capture.public_url("myapp://a#x"))
        self.assertEqual(("myapp://a", True), device_capture.public_url("myapp://a#x?y"))
        self.assertEqual(("myapp://a", True), device_capture.public_url("myapp://a?x#y"))
        shown, _ = device_capture.public_url("myapp://" + "a" * 500)
        self.assertEqual(device_capture.OPEN_SHOWN_LIMIT + 1, len(shown))
        self.assertTrue(shown.endswith("…"))


class OpenBase(Languages):
    """An app that declares the URL scheme `myapp` in its Info.plist, as ImageCrate declares its languages."""
    def declare(self, *schemes, types=None):
        plist = self.bundle / "Info.plist"
        data = plistlib.dumps({"CFBundleURLTypes": types if types is not None else [{"CFBundleURLName": "x", "CFBundleURLSchemes": list(schemes)}]})
        plist.unlink(missing_ok=True)
        plist.write_bytes(data)

    def setUp(self):
        super().setUp()
        self.declare("myapp")

    def link(self, fake, link=LINK, **kwargs):
        return self.go(fake, open_url=link, **kwargs)

    def refused(self, pattern, fake=None, **kwargs):
        fake = fake or self.fake()
        with patch("device_capture.subprocess.run", fake), self.assertRaisesRegex(ValueError, pattern):
            shot(**{**dict(udid=UDID, out=self.out, app=APP, tidy=False, workspace=self.workspace, root=self.playbook,
                           language="ja-JP", relaunch=True), **kwargs})
        return fake


class OpenOptionTests(OpenBase):
    def test_a_link_means_nothing_without_a_language(self):
        for options in ({"open_url": LINK}, {"open_wait": 2}, {"open_url": LINK, "open_wait": 2}):
            with self.subTest(options):
                fake = self.refused("--language", language=None, relaunch=False, **options)
                self.assertEqual([], fake.calls)

    def test_a_wait_after_the_link_means_nothing_without_a_link(self):
        fake = self.refused("--open-url", open_wait=2)
        self.assertEqual([], fake.calls)

    def test_a_link_that_is_not_openable_is_refused_before_any_call(self):
        for bad in ("", "myapp", "http://example.com", "myapp://a b", "myapp://日本語", "-x://a", "myapp:", "file:///x"):
            with self.subTest(bad):
                fake = self.refused("--open-url", open_url=bad)
                self.assertEqual([], fake.calls)
                self.assertFalse(self.out.exists())

    def test_only_one_link_is_taken_per_run(self):
        fake = self.refused("1つだけ", open_url=[LINK, "myapp://screen/3"])
        self.assertEqual([], fake.calls)
        fake = self.refused("1つだけ", open_url=[])
        self.assertEqual([], fake.calls)
        fake = self.fake()
        self.link(fake, [LINK])
        self.assertEqual([[LINK]], fake.open_args())

    def test_a_bad_wait_after_the_link_is_refused_before_any_call(self):
        for wait in (-1, 61, 1000, "3", "", 1.5, True, [3]):
            with self.subTest(wait):
                fake = self.refused("--open-wait", open_url=LINK, open_wait=wait)
                self.assertEqual([], fake.calls)

    def test_the_limits_of_the_wait_after_the_link_are_allowed(self):
        for wait in (0, 1, 60):
            with self.subTest(wait):
                self.link(self.fake(), out=self.root / f"w{wait}", open_wait=wait)
                self.sleep.assert_called_with(wait)

    def test_the_wait_after_the_link_defaults_to_three_seconds(self):
        result = self.link(self.fake())
        self.assertEqual(3, result["open_url"]["wait_seconds"])
        self.assertEqual([call(8), call(3)], self.sleep.call_args_list)


class DeclaredSchemeTests(OpenBase):
    def test_the_schemes_come_from_every_entry_in_lowercase(self):
        self.declare(types=[{"CFBundleURLSchemes": ["MyApp", "other"]}, {"CFBundleURLSchemes": ["third"]}, {"CFBundleURLName": "none"}])
        self.assertEqual(["myapp", "other", "third"], device_capture.declared_url_schemes(self.bundle))

    def test_a_name_that_is_not_a_scheme_is_left_out(self):
        self.declare("ok", "has space", "1abc", "", "a" * 33, "x_y", "-dash", "w+x.y-z")
        self.assertEqual(["ok", "w+x.y-z"], device_capture.declared_url_schemes(self.bundle))
        self.declare(types=[{"CFBundleURLSchemes": [5, True, 1.5, ["x"], {"a": 1}, "fine"]}])
        self.assertEqual(["fine"], device_capture.declared_url_schemes(self.bundle))

    def test_a_declaration_of_the_wrong_kind_gives_none(self):
        for types in ("myapp", 5, {"CFBundleURLSchemes": ["myapp"]}, [5], [["myapp"]], ["myapp"], [{"CFBundleURLSchemes": "myapp"}],
                      [{"CFBundleURLSchemes": {"a": "b"}}], []):
            with self.subTest(repr(types)):
                self.declare(types=types)
                self.assertEqual([], device_capture.declared_url_schemes(self.bundle))

    def test_an_info_plist_that_cannot_be_read_gives_none(self):
        plist = self.bundle / "Info.plist"
        plist.unlink()
        self.assertEqual([], device_capture.declared_url_schemes(self.bundle))
        plist.write_text("not a plist")
        self.assertEqual([], device_capture.declared_url_schemes(self.bundle))
        plist.unlink()
        target = self.root / "elsewhere.plist"
        target.write_bytes(plistlib.dumps({"CFBundleURLTypes": [{"CFBundleURLSchemes": ["myapp"]}]}))
        plist.symlink_to(target)
        self.assertEqual([], device_capture.declared_url_schemes(self.bundle))
        plist.unlink()
        plist.write_bytes(b"x" * (device_capture.PLIST_LIMIT + 1))
        self.assertEqual([], device_capture.declared_url_schemes(self.bundle))

    def test_the_number_of_entries_read_is_bounded(self):
        many = [f"s{number}" for number in range(device_capture.DECLARED_LIMIT + 50)]
        self.declare(*many)
        self.assertEqual(device_capture.DECLARED_LIMIT, len(device_capture.declared_url_schemes(self.bundle)))
        self.declare(types=[{"CFBundleURLSchemes": [name]} for name in many])
        self.assertEqual(device_capture.DECLARED_LIMIT, len(device_capture.declared_url_schemes(self.bundle)))

    def test_the_check_itself_does_not_depend_on_the_case_it_is_given(self):
        self.declare("myapp")
        for scheme in ("myapp", "MyApp", "MYAPP"):
            with self.subTest(scheme):
                self.assertIsNone(device_capture.check_open_scheme(self.bundle, scheme))
        with self.assertRaisesRegex(ValueError, "「other」"):
            device_capture.check_open_scheme(self.bundle, "Other")

    def test_a_scheme_the_app_does_not_declare_is_refused_before_anything_changes(self):
        for tidy in (False, True):
            fake = self.refused("「other」を宣言していない", open_url="other://x", tidy=tidy)
            self.assertEqual([("list", None), ("spawn", None), ("get_app_container", None)], fake.subs())
            self.assertFalse(self.out.exists())

    def test_the_refusal_names_what_the_app_declares_and_never_the_query(self):
        self.declare("myapp", "other")
        fake = self.fake()
        with patch("device_capture.subprocess.run", fake), self.assertRaises(ValueError) as caught:
            shot(UDID, self.out, APP, False, self.workspace, self.playbook, language="ja-JP", relaunch=True,
                 open_url="third://x?token=SECRET123#frag-SECRET456")
        text = str(caught.exception)
        self.assertIn("myapp、other", text)
        self.assertIn("CFBundleURLTypes", text)
        self.assertNotIn("SECRET", text)

    def test_an_app_that_declares_nothing_cannot_be_given_a_link(self):
        self.declare(types=[])
        fake = self.refused("なし", open_url=LINK)
        self.assertEqual([], fake.launch_args())

    def test_the_scheme_is_compared_without_regard_to_case(self):
        for declared, link in (("MyApp", "myapp://x"), ("myapp", "MYAPP://x"), ("MyApp", "MyApp://X")):
            with self.subTest(f"{declared} {link}"):
                self.declare(declared)
                fake = self.fake()
                result = self.link(fake, link, out=self.root / f"{declared}-{link[:3]}")
                self.assertEqual([[link]], fake.open_args(), "the link is passed on as it was given")
                self.assertEqual("myapp", result["open_url"]["scheme"], "the scheme is reported in lowercase")

    def test_a_web_scheme_is_refused_even_when_the_app_declares_it(self):
        self.declare("https", "http", "myapp")
        for link in ("https://example.com", "http://example.com", "file:///x"):
            with self.subTest(link):
                fake = self.refused("開くのは", open_url=link)
                self.assertEqual([], fake.calls)

    def test_the_languages_are_still_checked_first_when_a_link_is_given(self):
        fake = self.refused("言語", open_url=LINK, language="fr")
        self.assertEqual([], fake.open_args())


class OpenShotTests(OpenBase):
    def test_the_link_is_opened_after_the_restart_and_before_the_shot_and_the_app_is_started_again_without_it(self):
        fake = self.fake()
        self.link(fake)
        self.assertEqual([("list", None), ("spawn", None), ("get_app_container", None), ("spawn", None), ("spawn", None),
                          ("launch", None), ("spawn", None), ("openurl", None), ("spawn", None), ("io", None),
                          ("launch", None)], fake.subs())
        self.assertEqual([[LINK]], fake.open_args())
        self.assertEqual([["-AppleLanguages", "(ja-JP)", "-AppleLocale", "ja_JP"], []], fake.launch_args())
        argv = [argv for argv, _ in fake.calls if argv[2] == "openurl"][0]
        self.assertEqual([XCRUN, "simctl", "openurl", UDID, LINK], argv)

    def test_each_wait_comes_after_the_step_it_waits_for(self):
        fake = self.fake()
        seen = []
        self.sleep.side_effect = lambda seconds: seen.append((seconds, fake.launched, fake.opened, fake.shots))
        self.link(fake, wait=5, open_wait=2)
        self.assertEqual([(5, 1, 0, 0), (2, 1, 1, 0)], seen)

    def test_every_language_gets_the_restart_the_link_and_the_shot_in_that_order(self):
        fake = self.fake()
        seen = []
        self.sleep.side_effect = lambda seconds: seen.append((seconds, fake.launched, fake.opened, fake.shots))
        result = self.link(fake, language=TWO, wait=5, open_wait=2)
        self.assertEqual([("list", None), ("spawn", None), ("get_app_container", None), ("spawn", None), ("spawn", None),
                          ("launch", None), ("spawn", None), ("openurl", None), ("spawn", None), ("io", None),
                          ("launch", None), ("spawn", None), ("openurl", None), ("spawn", None), ("io", None),
                          ("launch", None)], fake.subs())
        self.assertEqual([(5, 1, 0, 0), (2, 1, 1, 0), (5, 2, 1, 1), (2, 2, 2, 1)], seen)
        self.assertEqual([[LINK], [LINK]], fake.open_args())
        self.assertEqual([["-AppleLanguages", "(ja-JP)", "-AppleLocale", "ja_JP"],
                          ["-AppleLanguages", "(en-US)", "-AppleLocale", "en_US"], []], fake.launch_args())
        self.assertEqual(["ja-JP", "en-US"], [file["language"] for file in result["files"]])
        self.assertTrue((self.out / "ja-JP" / "01.png").is_file() and (self.out / "en-US" / "01.png").is_file())

    def test_the_status_bar_is_tidied_once_and_cleared_once_around_all_the_links(self):
        fake = self.fake()
        result = self.link(fake, language=TWO, tidy=True)
        subs = fake.subs()
        self.assertEqual((1, 1), (subs.count(("status_bar", "override")), subs.count(("status_bar", "clear"))))
        self.assertLess(subs.index(("status_bar", "override")), subs.index(("openurl", None)))
        self.assertEqual(("status_bar", "clear"), subs[-1])
        self.assertEqual({"requested": True, "changed": True, "restored": True}, result["status_bar"])

    def test_the_result_says_what_was_opened_and_what_was_not_checked(self):
        result = self.link(self.fake(), wait=1, open_wait=4)
        self.assertEqual({"shown": LINK, "scheme": "myapp", "has_query": False, "wait_seconds": 4, "declared_by_app": True,
                          "front_checked": False}, result["open_url"])
        self.assertEqual(1, result["language"]["wait_seconds"])
        notes = " ".join(result["notes"])
        for word in ("リンクを開いた後の画面", f"リンク「{LINK}」を開き、4秒待ってから撮りました", "確認していません", "確かめてください",
                     "元に戻せません", "スキーム「myapp」を宣言している", "どのアプリが開くかは分かりません", "再起動前に開いていた画面には戻りません"):
            self.assertIn(word, notes)
        self.assertNotIn("再起動直後の画面", notes)
        self.assertNotIn("結果にも注記にも出していません", notes)

    def test_the_result_of_several_languages_carries_one_open_entry(self):
        result = self.link(self.fake(), language=TWO)
        self.assertEqual("myapp", result["open_url"]["scheme"])
        self.assertNotIn("open_url", result["languages"])
        notes = " ".join(result["notes"])
        self.assertIn("各言語でのリンクを開いた後の画面", notes)
        self.assertIn("各言語で、再起動して待った後に", notes)

    def test_the_query_and_the_fragment_are_in_no_result_no_note_and_no_message(self):
        fake = self.fake()
        result = self.link(fake, SECRET_LINK)
        self.assertEqual([[SECRET_LINK]], fake.open_args(), "the whole link is what is opened")
        self.assertEqual(("myapp://screen/2", True), (result["open_url"]["shown"], result["open_url"]["has_query"]))
        self.assertNotIn("SECRET", json.dumps(result, ensure_ascii=False))
        self.assertIn("結果にも注記にも出していません", " ".join(result["notes"]))

    def test_a_shot_without_a_link_is_the_same_as_before(self):
        fake = self.fake()
        result = self.go(fake)
        self.assertNotIn("open_url", result)
        self.assertEqual([], fake.open_args())
        self.assertEqual(1, len(self.sleep.call_args_list))
        notes = " ".join(result["notes"])
        self.assertIn("再起動直後の画面", notes)
        self.assertNotIn("リンク", notes)

    def test_the_link_changes_nothing_in_the_files_the_shot_writes(self):
        self.link(self.fake())
        self.assertEqual(["01.png"], sorted(child.name for child in self.out.iterdir()))


class OpenPutBackTests(OpenBase):
    def assert_put_back(self, fake, tidy, launches=2):
        found = fake.launch_args()
        self.assertEqual(launches, len(found))
        self.assertEqual([], found[-1], "the last launch is the one without a language")
        if tidy:
            self.assertEqual(("status_bar", "clear"), fake.subs()[-1])
            self.assertEqual(1, fake.subs().count(("status_bar", "clear")))

    def test_the_app_is_started_again_after_every_kind_of_failure_of_the_link(self):
        cases = (("open fails", dict(opens=[1]), "リンクを開けませんでした"),
                 ("open times out", dict(raises={"openurl": subprocess.TimeoutExpired(["xcrun"], 30)}), "simctl openurl が30秒"),
                 ("tool vanishes", dict(raises={"openurl": FileNotFoundError("x")}), "xcrun simctl"),
                 ("app is gone after the link", dict(gone_after_open=1), "リンクを開いた後、アプリが起動した状態になっていません"))
        for tidy in (False, True):
            for label, options, pattern in cases:
                fake = self.fake(**options)
                out = self.root / f"{label}-{tidy}".replace(" ", "-")
                with self.subTest(label, tidy=tidy), self.assertRaisesRegex(ValueError, pattern) as caught:
                    self.link(fake, SECRET_LINK, tidy=tidy, out=out)
                self.assertNotIn("SECRET", str(caught.exception))
                self.assert_put_back(fake, tidy)
                self.assertFalse(out.exists())

    def test_the_app_is_started_again_when_the_run_is_interrupted_at_the_link(self):
        fake = self.fake(raises={"openurl": KeyboardInterrupt()})
        with self.assertRaises(KeyboardInterrupt):
            self.link(fake, tidy=True)
        self.assert_put_back(fake, True)

    def test_the_wait_after_the_link_being_interrupted_still_starts_the_app_again(self):
        fake = self.fake()
        self.sleep.side_effect = lambda seconds: (_ for _ in ()).throw(KeyboardInterrupt()) if fake.opened else None
        with self.assertRaises(KeyboardInterrupt):
            self.link(fake, tidy=True)
        self.assert_put_back(fake, True)

    def test_a_failure_of_the_link_in_the_second_language_keeps_the_first_picture_and_says_so(self):
        for tidy in (False, True):
            fake = self.fake(opens=[0, 1])
            out = self.root / f"second-{tidy}"
            with self.subTest(tidy=tidy), self.assertRaises(ValueError) as caught:
                self.link(fake, SECRET_LINK, language=TWO, tidy=tidy, out=out)
            first = out / "ja-JP" / "01.png"
            self.assertTrue(first.is_file())
            self.assertFalse((out / "en-US").exists())
            text = str(caught.exception)
            self.assertIn("言語「en-US」の撮影で止まりました", text)
            self.assertIn("リンクを開けませんでした", text)
            self.assertIn(f"削除せずに残してあります: {first.resolve()}", text)
            self.assertNotIn("SECRET", text)
            self.assert_put_back(fake, tidy, launches=3)
            self.assertEqual(2, len(fake.open_args()))

    def test_a_failure_of_the_link_in_the_first_language_leaves_no_folder_and_stops_the_rest(self):
        fake = self.fake(opens=[1])
        with self.assertRaisesRegex(ValueError, "言語「ja-JP」の撮影で止まりました"):
            self.link(fake, language=TWO)
        self.assertFalse(self.out.exists())
        self.assertEqual(1, len(fake.open_args()))
        self.assert_put_back(fake, False, launches=2)

    def test_a_restart_that_cannot_be_undone_says_how_after_a_failed_link(self):
        command = f"xcrun simctl launch --terminate-running-process {UDID} {APP}"
        with self.assertRaisesRegex(ValueError, re.escape(command)):
            self.link(self.fake(opens=[1], launches=[0, 1]))

    def test_nothing_is_opened_when_the_restart_itself_fails(self):
        fake = self.fake(launches=[1])
        with self.assertRaisesRegex(ValueError, "再起動できませんでした"):
            self.link(fake)
        self.assertEqual([], fake.open_args())
        self.assert_put_back(fake, False)


class OpenCommandTests(OpenBase):
    def call(self, **kwargs):
        options = {"device_action": "shot", "device": UDID, "out": str(self.out), "app": APP, "clean_status_bar": False,
                   "language": "ja-JP", "relaunch": True, "locale": None, "wait": None, "open_url": None, "open_wait": None}
        with database(self.workspace) as db:
            return execute(self.workspace, db, argparse.Namespace(command="device-capture", **{**options, **kwargs}))

    def test_the_command_passes_the_link_and_its_wait_on_and_saves_nothing_in_storegate(self):
        def counts():
            with database(self.workspace) as db:
                return {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        before = counts()
        fake = self.fake()
        with patch("device_capture.subprocess.run", fake):
            taken = self.call(open_url=[LINK], open_wait=6, wait=7)["device_capture"]
        self.assertEqual([[LINK]], fake.open_args())
        self.assertEqual((6, 7), (taken["open_url"]["wait_seconds"], taken["language"]["wait_seconds"]))
        self.assertEqual([call(7), call(6)], self.sleep.call_args_list)
        self.assertEqual(before, counts())

    def test_the_command_refuses_a_link_that_is_wrong_before_any_call(self):
        for options, pattern in (({"open_url": ["http://example.com"]}, "http"), ({"open_url": [LINK, LINK]}, "1つだけ"),
                                 ({"open_wait": 3}, "--open-url"), ({"open_url": [LINK], "language": None, "relaunch": False}, "--language"),
                                 ({"open_url": [LINK], "open_wait": 99}, "--open-wait")):
            fake = self.fake()
            with self.subTest(options), patch("device_capture.subprocess.run", fake), self.assertRaisesRegex(ValueError, pattern):
                self.call(**options)
            self.assertEqual([], fake.calls)


def raw_png(width, height, lines, color=2):
    """A PNG whose scanlines are `lines` (each the bytes of one row of pixels), none of them filtered."""
    body = b"".join(b"\x00" + line for line in lines)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0)
    return PNG + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(body)) + chunk(b"IEND", b"")


def two_colors(width, height, main_count, main=(255, 255, 255), other=(0, 0, 0), color=2):
    """A picture with exactly `main_count` pixels of `main`; the rest are `other` and come first, so they are the top rows."""
    opaque = (255,) if color == 6 else ()
    cells = [bytes((*other, *opaque))] * (width * height - main_count) + [bytes((*main, *opaque))] * main_count
    lines = [b"".join(cells[row * width:(row + 1) * width]) for row in range(height)]
    return raw_png(width, height, lines, color)


class ContentCheckTests(Languages):
    """A picture that is nearly one colour is a launch screen or a screen not drawn yet: told in the result, never stopped."""
    BLANK = two_colors(20, 20, 399)      # one pixel of 400 is not white: 99.75%
    VARIED = two_colors(20, 20, 200)     # half and half: 50%

    def test_a_blank_picture_is_kept_and_named_in_the_result_and_the_notes(self):
        fake = Fake(picture=self.BLANK)
        result = self.run_shot(fake)
        self.assertEqual(self.BLANK, Path(result["file"]["path"]).read_bytes())
        self.assertEqual({"state": "nearly_one_color", "dominant_color": "#ffffff", "dominant_share": 0.9975,
                          "threshold": device_capture.NEARLY_ONE_COLOR}, result["file"]["content_check"])
        note = next(note for note in result["notes"] if "ほぼ1色" in note)
        for word in ("#ffffffが全体の99.75%", "99%以上", "起動画面", "消さずに残してあります", "そのままで構いません",
                     "撮りたい画面がシミュレータに出ているか"):
            self.assertIn(word, note)
        self.assertNotIn("--wait", note)
        self.assertEqual([("list", None), ("io", None)], fake.subs())
        json.dumps(result)

    def test_a_picture_that_is_not_nearly_one_colour_says_nothing(self):
        result = self.run_shot(Fake(picture=self.VARIED))
        self.assertEqual({"state": "varied", "threshold": device_capture.NEARLY_ONE_COLOR}, result["file"]["content_check"])
        self.assertFalse(any("ほぼ1色" in note or "判定できません" in note for note in result["notes"]))

    def test_a_picture_read_to_the_end_that_falls_just_short_carries_its_colour_and_share(self):
        result = self.run_shot(Fake(picture=two_colors(10, 10, 98)))
        self.assertEqual({"state": "varied", "dominant_color": "#ffffff", "dominant_share": 0.98,
                          "threshold": device_capture.NEARLY_ONE_COLOR}, result["file"]["content_check"])
        self.assertFalse(any("ほぼ1色" in note for note in result["notes"]))

    def test_the_share_the_measuring_is_asked_for_is_the_threshold(self):
        with patch("device_capture.png_pixels.dominant_color", return_value={"state": "ok", "complete": False}) as measured:
            check = device_capture.check_content(self.write_picture())
        self.assertEqual(self.VARIED, measured.call_args[0][0])
        self.assertEqual(device_capture.NEARLY_ONE_COLOR, measured.call_args[0][1])
        self.assertEqual({"state": "varied", "threshold": device_capture.NEARLY_ONE_COLOR}, check)

    def test_a_share_just_under_one_is_floored_and_never_shown_as_one(self):
        almost = {"state": "ok", "complete": True, "pixels": 100000, "color": "#123456", "count": 99996, "share": 0.99996}
        with patch("device_capture.png_pixels.dominant_color", return_value=almost):
            check = device_capture.check_content(self.write_picture())
        self.assertEqual(("nearly_one_color", 0.9999), (check["state"], check["dominant_share"]))

    def test_only_a_picture_read_to_the_end_can_be_nearly_one_colour(self):
        whole = {"state": "ok", "complete": True, "pixels": 1000, "color": "#123456", "count": 995, "share": 0.995}
        with patch("device_capture.png_pixels.dominant_color", return_value=whole):
            self.assertEqual({"state": "nearly_one_color", "dominant_color": "#123456", "dominant_share": 0.995,
                              "threshold": 0.99}, device_capture.check_content(self.write_picture()))
        with patch("device_capture.png_pixels.dominant_color", return_value={**whole, "complete": False}):
            self.assertEqual("varied", device_capture.check_content(self.write_picture())["state"])

    def test_the_share_that_counts_is_99_percent_and_exactly_that_counts(self):
        self.assertEqual(0.99, device_capture.NEARLY_ONE_COLOR)
        for count, state in ((99, "nearly_one_color"), (100, "nearly_one_color"), (98, "varied"), (50, "varied")):
            result = self.run_shot(Fake(picture=two_colors(10, 10, count)), out=self.root / f"out{count}")
            self.assertEqual(state, result["file"]["content_check"]["state"], count)

    def test_the_share_is_shown_rounded_down_and_never_as_a_whole(self):
        result = self.run_shot(Fake(picture=two_colors(100, 100, 9999)))
        check = result["file"]["content_check"]
        self.assertEqual(0.9999, check["dominant_share"])
        self.assertTrue(any("99.99%" in note for note in result["notes"]))
        self.assertEqual(1.0, self.run_shot(Fake(picture=two_colors(10, 10, 100)), out=self.root / "whole")["file"]["content_check"]["dominant_share"])

    def test_a_picture_with_an_alpha_channel_is_judged_too(self):
        result = self.run_shot(Fake(picture=two_colors(20, 20, 399, color=6)))
        self.assertEqual(("nearly_one_color", "#ffffff"), (result["file"]["content_check"]["state"], result["file"]["content_check"]["dominant_color"]))

    def test_a_full_size_picture_is_judged_from_its_real_pixels(self):
        width, height = IPHONE_LARGE
        status_bar = 20 * width  # 20 rows of 2796 differ: 0.7% of the picture
        result = self.run_shot(Fake(picture=two_colors(width, height, width * height - status_bar, main=(250, 250, 250), other=(10, 20, 30))))
        check = result["file"]["content_check"]
        self.assertEqual(("nearly_one_color", "#fafafa"), (check["state"], check["dominant_color"]))
        self.assertEqual(0.9928, check["dominant_share"])
        self.assertEqual("listed", result["size"]["state"])

    def test_the_wait_is_named_when_the_app_was_restarted_and_not_when_it_was_not(self):
        result = self.go(self.fake(picture=self.BLANK), wait=3)
        note = next(note for note in result["notes"] if "ほぼ1色" in note)
        for word in ("待ちは3秒でした", "--wait を長くして撮り直す"):
            self.assertIn(word, note)
        self.assertNotIn("シミュレータに出ているか", note)
        self.assertEqual("nearly_one_color", result["file"]["content_check"]["state"])
        self.assertNotIn("nearly_one_color", result["language"])

    def test_a_blank_picture_still_gets_its_app_and_status_bar_put_back(self):
        fake = self.fake(picture=self.BLANK)
        result = self.go(fake, tidy=True)
        # The two spawns after the container read the simulator's own language and region, which is not this check's.
        self.assertEqual([("list", None), ("spawn", None), ("get_app_container", None), ("spawn", None), ("spawn", None),
                          ("status_bar", "list"), ("status_bar", "override"), ("launch", None), ("spawn", None), ("io", None),
                          ("launch", None), ("status_bar", "clear")], fake.subs())
        self.assertEqual({"requested": True, "changed": True, "restored": True}, result["status_bar"])
        self.assertTrue(result["language"]["restored"])

    def test_only_the_blank_languages_are_named_and_every_picture_is_kept(self):
        fake = self.fake(pictures=[self.VARIED, self.BLANK])
        result = self.go(fake, language=TWO)
        self.assertEqual(["en-US"], result["languages"]["nearly_one_color"])
        self.assertEqual(["varied", "nearly_one_color"], [file["content_check"]["state"] for file in result["files"]])
        note = next(note for note in result["notes"] if "ほぼ1色" in note)
        self.assertIn("「en-US」（#ffffffが99.75%）", note)
        self.assertNotIn("ja-JP", note)
        self.assertIn("待ちは8秒でした", note)
        self.assertTrue((self.out / "ja-JP" / "01.png").is_file() and (self.out / "en-US" / "01.png").is_file())
        self.assertEqual(1, [name for name, _ in fake.subs()].count("launch") - 2)

    def test_when_every_language_is_blank_all_are_named_in_order_in_one_note(self):
        result = self.go(self.fake(pictures=[self.BLANK, two_colors(20, 20, 400)]), language=TWO)
        self.assertEqual(TWO, result["languages"]["nearly_one_color"])
        notes = [note for note in result["notes"] if "ほぼ1色" in note]
        self.assertEqual(1, len(notes))
        self.assertLess(notes[0].index("「ja-JP」"), notes[0].index("「en-US」"))

    def test_no_blank_language_leaves_the_result_as_it_was(self):
        result = self.go(self.fake(pictures=[self.VARIED, two_colors(20, 20, 150)]), language=TWO)
        self.assertNotIn("nearly_one_color", result["languages"])
        self.assertFalse(any("ほぼ1色" in note for note in result["notes"]))

    def test_a_picture_that_cannot_be_judged_is_kept_and_says_why(self):
        result = self.run_shot(Fake())
        self.assertEqual({"state": "unchecked", "reason": "unreadable", "message": device_capture.UNCHECKED["unreadable"]},
                         result["file"]["content_check"])
        note = next(note for note in result["notes"] if "判定できません" in note)
        self.assertIn(device_capture.UNCHECKED["unreadable"], note)
        self.assertIn("画像を見て", note)
        self.assertTrue(Path(result["file"]["path"]).is_file())

    def test_the_languages_that_could_not_be_judged_are_named(self):
        result = self.go(self.fake(pictures=[png(*IPHONE_LARGE), self.BLANK]), language=TWO)
        self.assertEqual(["unchecked", "nearly_one_color"], [file["content_check"]["state"] for file in result["files"]])
        note = next(note for note in result["notes"] if "判定できなかった画像" in note)
        self.assertIn("「ja-JP」", note)
        self.assertNotIn("「en-US」", note)
        self.assertEqual(["en-US"], result["languages"]["nearly_one_color"])

    def test_every_reason_the_measuring_gives_has_a_message(self):
        for reason in ("not_png", "truncated", "unsupported_format", "interlaced", "too_large", "unreadable", "too_slow", "no_array"):
            self.assertIn(reason, device_capture.UNCHECKED)
            with patch("device_capture.png_pixels.dominant_color", return_value={"state": "unchecked", "reason": reason}):
                check = device_capture.check_content(self.write_picture())
            self.assertEqual((reason, device_capture.UNCHECKED[reason]), (check["reason"], check["message"]))
        with patch("device_capture.png_pixels.dominant_color", return_value={"state": "unchecked", "reason": "something new"}):
            self.assertEqual(device_capture.UNCHECKED["error"], device_capture.check_content(self.write_picture())["message"])

    def write_picture(self):
        path = self.root / "picture.png"
        path.write_bytes(self.VARIED)
        return path

    def test_a_check_that_fails_in_any_way_never_stops_the_shot(self):
        for error in (RuntimeError("boom"), ValueError("bad"), MemoryError(), OSError("gone"), ZeroDivisionError(), KeyError("k")):
            out = self.root / type(error).__name__
            with patch("device_capture.png_pixels.dominant_color", side_effect=error):
                result = self.go(self.fake(), out=out)
            self.assertEqual("unchecked", result["file"]["content_check"]["state"], error)
            self.assertEqual("error", result["file"]["content_check"]["reason"], error)
            self.assertTrue(Path(result["file"]["path"]).is_file())
            self.assertTrue(result["language"]["restored"])

    def test_a_picture_that_cannot_be_read_back_is_unchecked(self):
        with patch("device_capture.Path.read_bytes", side_effect=OSError("gone")):
            check = device_capture.check_content(self.root / "missing.png")
        self.assertEqual(("unchecked", "error"), (check["state"], check["reason"]))
        self.assertEqual("unchecked", device_capture.check_content(self.root / "missing.png")["state"])

    def test_the_check_runs_after_the_device_is_put_back_and_reads_the_saved_file(self):
        fake = self.fake(picture=self.BLANK)
        seen = []

        def spy(data, at_least):
            seen.append((fake.subs()[-2:], data))
            return {"state": "unchecked", "reason": "unreadable"}
        with patch("device_capture.png_pixels.dominant_color", side_effect=spy):
            result = self.go(fake, tidy=True)
        self.assertEqual([([("launch", None), ("status_bar", "clear")], self.BLANK)], seen)
        self.assertEqual(self.BLANK, Path(result["file"]["path"]).read_bytes())

    def test_an_interrupt_during_the_check_is_not_swallowed_and_leaves_the_device_and_the_picture_as_they_should_be(self):
        fake = self.fake(picture=self.BLANK)
        with patch("device_capture.png_pixels.dominant_color", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.go(fake, tidy=True)
        self.assertEqual(("status_bar", "clear"), fake.subs()[-1])
        self.assertEqual(("launch", None), fake.subs()[-2])
        self.assertEqual(self.BLANK, (self.out / "01.png").read_bytes())

    def test_the_check_leaves_the_picture_and_the_folder_as_they_were(self):
        result = self.go(self.fake(picture=self.BLANK), language=TWO)
        for file in result["files"]:
            self.assertEqual(file["sha256"], hashlib.sha256(Path(file["path"]).read_bytes()).hexdigest())
            self.assertEqual(len(self.BLANK), file["bytes"])
        self.assertEqual(["01.png"], [child.name for child in (self.out / "ja-JP").iterdir()])

    def test_a_failed_shot_runs_no_check(self):
        with patch("device_capture.png_pixels.dominant_color", side_effect=AssertionError("checked")):
            with self.assertRaises(ValueError):
                self.run_shot(Fake(shot=1))

    def test_a_picture_is_judged_once_per_file_and_never_a_leftover_in_the_folder(self):
        (self.out / "ja-JP").mkdir(parents=True)
        (self.out / "ja-JP" / "01.png").write_bytes(self.VARIED)
        seen = []
        with patch("device_capture.png_pixels.dominant_color", side_effect=lambda data, at_least: seen.append(data) or {"state": "unchecked", "reason": "error"}):
            self.go(self.fake(picture=self.BLANK), language=TWO)
        self.assertEqual([self.BLANK, self.BLANK], seen)


class OpenBlankTests(OpenBase):
    """A blank picture taken after a link is opened points at --open-wait, the wait that decides when the opened screen is drawn."""
    BLANK = two_colors(20, 20, 399)

    def test_the_advice_names_the_link_wait_and_not_the_restart_wait(self):
        result = self.link(self.fake(picture=self.BLANK), wait=7, open_wait=2)
        note = next(note for note in result["notes"] if "ほぼ1色" in note)
        for word in ("リンクを開いてから撮るまでの待ちは2秒でした", "--open-wait を長くして撮り直す"):
            self.assertIn(word, note)
        for word in ("--wait", "7秒", "再起動から撮るまで"):
            self.assertNotIn(word, note)
        self.assertEqual("nearly_one_color", result["file"]["content_check"]["state"])

    def test_the_default_link_wait_is_named_when_none_was_given(self):
        result = self.link(self.fake(picture=self.BLANK))
        note = next(note for note in result["notes"] if "ほぼ1色" in note)
        self.assertIn(f"待ちは{device_capture.OPEN_WAIT_DEFAULT}秒でした", note)

    def test_without_a_link_the_restart_wait_is_still_the_one_named(self):
        result = self.go(self.fake(picture=self.BLANK), wait=7)
        note = next(note for note in result["notes"] if "ほぼ1色" in note)
        self.assertIn("再起動から撮るまでの待ちは7秒でした。--wait を長くして", note)
        self.assertNotIn("--open-wait", note)


class PerLanguageLocaleTests(Languages):
    """`--language en=en_GB`: a locale for one language of a run, carried in the same argument as the language."""
    TRIO = ["ja-JP", "en=en_GB", "zh-hans=zh_CN"]

    def refused(self, pattern, **kwargs):
        fake = self.fake()
        with self.assertRaisesRegex(ValueError, pattern) as caught:
            self.run_shot(fake, **{"app": APP, "relaunch": True, **kwargs})
        self.assertEqual([], fake.calls)
        self.assertFalse(self.out.exists())
        return str(caught.exception)

    def plan(self, languages, locale=None):
        return device_capture.check_language_options(languages, True, locale, None, APP)

    def test_a_pair_is_split_at_the_equals_sign_and_each_language_keeps_its_own_locale(self):
        plan = self.plan(self.TRIO)
        self.assertEqual([{"language": "ja-JP", "locale": "ja_JP"}, {"language": "en", "locale": "en_GB"},
                          {"language": "zh-Hans", "locale": "zh_CN"}], plan["items"])
        self.assertEqual(["en", "zh-Hans"], plan["explicit"])
        self.assertTrue(plan["locale_given"])

    def test_a_given_locale_wins_over_the_one_made_from_the_language(self):
        plan = self.plan(["en-US=en_GB", "pt-BR=pt_PT", "ja-JP"])
        self.assertEqual(["en_GB", "pt_PT", "ja_JP"], [item["locale"] for item in plan["items"]])
        self.assertEqual(["en-US", "pt-BR"], plan["explicit"])

    def test_a_run_without_a_pair_is_what_it_was(self):
        plan = self.plan(["ja", "en-US", "zh-Hans"])
        self.assertEqual([None, "en_US", None], [item["locale"] for item in plan["items"]])
        self.assertEqual([], plan["explicit"])
        self.assertFalse(plan["locale_given"])

    def test_one_language_takes_a_pair_as_text_or_as_a_list_of_one(self):
        for languages in ("en=en_GB", ["en=en_GB"]):
            with self.subTest(languages):
                self.assertEqual([{"language": "en", "locale": "en_GB"}], self.plan(languages)["items"])

    def test_the_locale_option_still_gives_a_locale_to_the_one_language_and_counts_as_given(self):
        plan = self.plan("en", "en_GB")
        self.assertEqual([{"language": "en", "locale": "en_GB"}], plan["items"])
        self.assertEqual(["en"], plan["explicit"])
        self.assertTrue(plan["locale_given"])

    def test_the_locale_option_and_a_pair_are_never_taken_together(self):
        for languages in ("en=en_GB", ["en=en_GB"], ["en=en_GB", "ja"], ["ja", "en=en_GB"]):
            with self.subTest(languages):
                self.refused("一緒には使えません", language=languages, locale="en_GB")

    def test_the_locale_option_with_several_languages_points_to_the_pair_form(self):
        text = self.refused("--locale は、言語を1つだけ", language=["ja", "en"], locale="ja_JP")
        self.assertIn("--language en=en_GB", text)

    def test_a_pair_that_is_not_a_language_and_a_locale_is_refused_before_anything_is_called(self):
        for bad in ("en=", "=en_GB", "=", "en=en_GB=x", "en==en_GB", "en=en-GB", "en=EN_GB", "en=en_gb", "en=e_GB", "en=en_GBR",
                    "en=en_GB ", "en = en_GB", " en=en_GB", "en=en_GB;id", "en=--console", "en;id=en_GB", "japanese=en_GB", "en=es_419"):
            with self.subTest(bad):
                text = self.refused("--language", language=["ja", bad])
                self.assertNotIn(";id", text)
                self.assertNotIn("console", text)

    def test_the_message_tells_a_broken_pair_from_a_region_of_the_wrong_form(self):
        for bad in ("en=", "=en_GB", "en=en_GB=x", "en==en_GB"):
            with self.subTest(bad):
                self.refused("「言語=地域」の形で1つだけ", language=["ja", bad])
        for bad in ("en=en-GB", "en=EN_GB", "en=en_gb", "en=es_419"):
            with self.subTest(bad):
                self.refused("地域は、en_GB のような形", language=["ja", bad])

    def test_a_pair_among_things_that_are_not_text_is_refused_too(self):
        for languages in (["en=en_GB", 5], ["en=en_GB", None], [5]):
            with self.subTest(languages):
                self.refused("言語の形", language=languages)

    def test_one_language_with_two_locales_is_refused_as_a_repeat(self):
        for languages in (["en=en_US", "en=en_GB"], ["en", "en=en_GB"], ["en-us=en_US", "en-US"]):
            with self.subTest(languages):
                self.refused("重複", language=languages)

    def test_the_limit_on_the_number_of_languages_counts_pairs_too(self):
        ten = [f"a{letter}=a{letter}_GB" for letter in "abcdefghi"] + ["aj"]
        self.assertEqual(10, len(self.plan(ten)["items"]))
        self.refused("10個まで", language=ten + ["ak=ak_GB"])

    def test_the_language_part_of_a_locale_is_compared_by_form_only(self):
        for language, locale, differs in (("ja-JP", "en_US", True), ("ja", "en_GB", True), ("en-US", "en_GB", False),
                                          ("zh-Hans", "zh_CN", False), ("pt-BR", "pt_PT", False), ("nb", "no_NO", True)):
            with self.subTest((language, locale)):
                self.assertEqual(differs, device_capture.language_part_differs(language, locale))

    def test_each_restart_gets_the_locale_of_its_own_language_and_the_last_one_gets_none(self):
        fake = self.fake()
        result = self.go(fake, language=self.TRIO)
        self.assertEqual([["-AppleLanguages", "(ja-JP)", "-AppleLocale", "ja_JP"],
                          ["-AppleLanguages", "(en)", "-AppleLocale", "en_GB"],
                          ["-AppleLanguages", "(zh-Hans)", "-AppleLocale", "zh_CN"], []], fake.launch_args())
        self.assertEqual([("ja-JP", "ja_JP"), ("en", "en_GB"), ("zh-Hans", "zh_CN")],
                         [(item["requested"], item["locale"]) for item in result["languages"]["items"]])
        for name in ("ja-JP", "en", "zh-Hans"):
            self.assertTrue((self.out / name / "01.png").is_file())
        self.assertTrue(result["languages"]["restored"])

    def test_the_result_keeps_its_shape_and_the_folders_are_named_by_the_language_alone(self):
        result = self.go(self.fake(), language=["en-US=en_GB", "ja"])
        self.assertEqual([{"requested": "en-US", "locale": "en_GB", "matched_folder": "en"},
                          {"requested": "ja", "locale": None, "matched_folder": "ja"}], result["languages"]["items"])
        self.assertEqual(["en-US", "ja"], sorted(child.name for child in self.out.iterdir()))

    def test_one_language_with_a_pair_gives_the_single_shape_with_its_locale(self):
        fake = self.fake()
        result = self.go(fake, language="en=en_GB")
        self.assertEqual([["-AppleLanguages", "(en)", "-AppleLocale", "en_GB"], []], fake.launch_args())
        self.assertEqual({"requested": "en", "locale": "en_GB", "matched_folder": "en"},
                         {key: result["language"][key] for key in ("requested", "locale", "matched_folder")})
        self.assertNotIn("languages", result)

    def test_a_language_without_a_locale_next_to_pairs_is_named_with_the_form_that_would_give_it_one(self):
        result = self.go(self.fake(), language=["ja", "en=en_GB"])
        note = [note for note in result["notes"] if "地域（--locale）を渡していない" in note]
        self.assertEqual(1, len(note))
        self.assertIn("ja", note[0])
        self.assertNotIn("「en」", note[0])
        self.assertIn("--language zh-Hans=zh_CN", note[0])

    def test_a_given_locale_is_noted_as_checked_for_its_form_only_and_a_derived_one_is_not(self):
        result = self.go(self.fake(), language=["ja-JP", "en=en_GB"])
        note = [note for note in result["notes"] if "形（en_GB のような形）だけ" in note]
        self.assertEqual(1, len(note))
        self.assertIn("「en」→ en_GB", note[0])
        self.assertNotIn("ja_JP", note[0])
        derived = self.go(self.fake(), language=TWO, out=self.root / "derived")
        self.assertFalse([note for note in derived["notes"] if "形（en_GB のような形）だけ" in note])
        self.assertFalse([note for note in derived["notes"] if "言語部分が違う" in note])

    def test_a_locale_of_another_language_is_noted_and_still_used(self):
        fake = self.fake()
        result = self.go(fake, language=["ja-JP=en_US", "en=en_GB"])
        self.assertEqual(["-AppleLanguages", "(ja-JP)", "-AppleLocale", "en_US"], fake.launch_args()[0])
        note = [note for note in result["notes"] if "言語部分が違う" in note]
        self.assertEqual(1, len(note))
        self.assertIn("「ja-JP」→ en_US", note[0])
        self.assertNotIn("en_GB", note[0])

    def test_the_same_language_with_another_region_is_not_noted_as_a_different_language(self):
        result = self.go(self.fake(), language=["en-US=en_GB", "zh-Hans=zh_CN", "pt-BR=pt_PT"])
        self.assertFalse([note for note in result["notes"] if "言語部分が違う" in note])

    def test_the_locale_option_for_one_language_gets_the_same_two_notes(self):
        result = self.go(self.fake(), language="ja", locale="en_US", out=self.root / "one")
        self.assertTrue([note for note in result["notes"] if "形（en_GB のような形）だけ" in note])
        self.assertTrue([note for note in result["notes"] if "言語部分が違う" in note])
        same = self.go(self.fake(), language="ja", locale="ja_JP", out=self.root / "same")
        self.assertTrue([note for note in same["notes"] if "形（en_GB のような形）だけ" in note])
        self.assertFalse([note for note in same["notes"] if "言語部分が違う" in note])

    def test_a_refused_pair_changes_nothing_on_the_simulator_even_with_the_status_bar_asked_for(self):
        fake = self.fake()
        with self.assertRaisesRegex(ValueError, "--language"):
            self.go(fake, language=["ja", "en=en-GB"], tidy=True)
        self.assertEqual([], fake.calls)
        self.assertFalse(self.out.exists())


class CliTests(unittest.TestCase):
    """The real command line, with the system's simulator tool left alone: every case here stops before it is called."""
    def run_cli(self, *args):
        import os
        import sys
        with tempfile.TemporaryDirectory() as directory:
            env = {**os.environ, "LAUNCHTOWER_WORKSPACE_DIR": str(Path(directory) / "ws")}
            done = subprocess.run([sys.executable, str(Path(device_capture.__file__).with_name("launchtower.py")), "device-capture", "shot",
                                   "--device", UDID, "--out", str(Path(directory) / "out"), *args],
                                  capture_output=True, encoding="utf-8", env=env, timeout=60, stdin=subprocess.DEVNULL)
        return done.returncode, done.stdout + done.stderr

    def test_the_new_options_exist_and_a_language_alone_is_refused(self):
        code, text = self.run_cli("--language", "ja-JP")
        self.assertNotEqual(0, code)
        self.assertIn("--relaunch", text)
        code, text = self.run_cli("--relaunch")
        self.assertNotEqual(0, code)
        self.assertIn("--language", text)

    def test_the_language_can_be_given_more_than_once(self):
        code, text = self.run_cli("--language", "ja", "--language", "en", "--app", APP, "--relaunch", "--locale", "ja_JP")
        self.assertNotEqual(0, code)
        self.assertIn("--locale", text)
        self.assertNotIn("unrecognized", text)
        code, text = self.run_cli("--language", "ja", "--language", "JA", "--app", APP, "--relaunch")
        self.assertNotEqual(0, code)
        self.assertIn("重複", text)
        code, text = self.run_cli("--language", "ja", "--language", "en")
        self.assertNotEqual(0, code)
        self.assertIn("--relaunch", text)

    def test_the_link_options_exist_and_are_refused_before_any_call_when_wrong(self):
        language = ("--language", "ja", "--app", APP, "--relaunch")
        for args, pattern in (
                (("--open-url", "myapp://screen"), "--language"), (("--open-wait", "2"), "--language"),
                ((*language, "--open-wait", "2"), "--open-url"), ((*language, "--open-url", "http://example.com"), "http"),
                ((*language, "--open-url", "myapp://a b"), "空白"), ((*language, "--open-url", "myapp://a", "--open-url", "myapp://b"), "1つだけ"),
                ((*language, "--open-url", "myapp://a", "--open-wait", "61"), "--open-wait")):
            with self.subTest(args):
                code, text = self.run_cli(*args)
                self.assertNotEqual(0, code)
                self.assertIn(pattern, text)
                self.assertNotIn("unrecognized", text)

    def test_a_link_wait_that_is_not_a_number_is_refused_by_the_parser(self):
        code, text = self.run_cli("--language", "ja", "--app", APP, "--relaunch", "--open-url", "myapp://a", "--open-wait", "soon")
        self.assertEqual(2, code)
        self.assertIn("--open-wait", text)

    def test_a_language_can_carry_its_own_locale_and_only_the_pair_form_is_checked_here(self):
        code, text = self.run_cli("--language", "ja", "--language", "en=en-GB", "--app", APP, "--relaunch")
        self.assertNotEqual(0, code)
        self.assertNotIn("unrecognized", text)
        self.assertIn("en_GB のような形", text)
        code, text = self.run_cli("--language", "en=en_GB", "--app", APP, "--relaunch", "--locale", "en_GB")
        self.assertNotEqual(0, code)
        self.assertIn("一緒には使えません", text)
        code, text = self.run_cli("--language", "ja", "--language", "en", "--app", APP, "--relaunch", "--locale", "ja_JP")
        self.assertNotEqual(0, code)
        self.assertIn("--language en=en_GB", text)

    def test_the_system_language_flag_exists_and_needs_a_language(self):
        code, text = self.run_cli("--require-system-language")
        self.assertNotEqual(0, code)
        self.assertIn("--language", text)
        self.assertNotIn("unrecognized", text)
        code, text = self.run_cli("--language", "ja", "--language", "en", "--app", APP, "--relaunch", "--require-system-language")
        self.assertNotEqual(0, code)
        self.assertIn("言語を1つだけ", text)
        self.assertNotIn("unrecognized", text)

    def test_a_wait_that_is_not_a_number_is_refused_by_the_parser(self):
        code, text = self.run_cli("--language", "ja", "--app", APP, "--relaunch", "--wait", "soon")
        self.assertEqual(2, code)
        self.assertIn("--wait", text)


def defaults_array(*items):
    """What `defaults read` prints for an array of strings: quoted when it has a hyphen or more, plain when it has not."""
    quoted = [item if item.isalnum() else f'"{item}"' for item in items]
    return "(\n" + ",\n".join(f"    {item}" for item in quoted) + ("\n" if quoted else "") + ")\n"


class SystemLanguageReadTests(Languages):
    """The simulator's own language is read with `defaults read` and never written."""
    def read(self, **kwargs):
        fake = self.fake(**kwargs)
        with patch("device_capture.subprocess.run", fake):
            return device_capture.read_system_language(UDID), fake

    def test_the_answer_of_a_real_simulator_is_read(self):
        # Read on a real iOS 27.2 simulator (Xcode 27.2, in Japanese) on 2026-12-09.
        system, fake = self.read()
        self.assertEqual({"primary": "ja-JP", "languages": ["ja-JP", "en-JP"], "locale": "ja_JP"}, system)
        self.assertEqual([["defaults", "read", "NSGlobalDomain", "AppleLanguages"], ["defaults", "read", "NSGlobalDomain", "AppleLocale"]],
                         fake.defaults_calls())
        self.assertEqual({15}, {kwargs["timeout"] for _, kwargs in fake.calls})

    def test_a_plain_entry_is_read_as_well_as_a_quoted_one_and_the_first_is_the_primary(self):
        system, _ = self.read(system_languages=defaults_array("en", "ja-JP", "zh-Hans-CN"))
        self.assertEqual((["en", "ja-JP", "zh-Hans-CN"], "en"), (system["languages"], system["primary"]))

    def test_the_spelling_is_made_standard_and_a_repeat_is_left_out(self):
        system, _ = self.read(system_languages=defaults_array("JA-jp", "ja-JP", "zh-hans"))
        self.assertEqual(["ja-JP", "zh-Hans"], system["languages"])

    def test_an_entry_that_is_not_a_language_tag_is_left_out_and_never_passed_on(self):
        hostile = defaults_array("--console", "ja;id", "ja_JP", "日本語", "x" * 80, "en-US")
        system, _ = self.read(system_languages=hostile)
        self.assertEqual((["en-US"], "en-US"), (system["languages"], system["primary"]))

    def test_the_list_is_cut_at_the_limit(self):
        many = [f"a{chr(97 + number)}" for number in range(20)]
        system, _ = self.read(system_languages=defaults_array(*many))
        self.assertEqual(device_capture.SYSTEM_LANGUAGES_LIMIT, len(system["languages"]))

    def test_an_answer_that_cannot_be_read_gives_no_language_and_no_error(self):
        for label, kwargs in (("a failing exit code", {"defaults_code": 1}), ("an empty array", {"system_languages": "(\n)\n"}),
                              ("an empty text", {"system_languages": ""}), ("not an array", {"system_languages": "ja-JP\n"}),
                              ("an unclosed array", {"system_languages": "(\n    \"ja-JP\"\n"}),
                              ("only hostile entries", {"system_languages": defaults_array("--x", "ja;id")})):
            with self.subTest(label):
                system, _ = self.read(**kwargs)
                self.assertEqual(({"primary": None, "languages": []}), {key: system[key] for key in ("primary", "languages")})

    def test_a_timeout_or_a_missing_tool_gives_no_language_and_no_error(self):
        for error in (subprocess.TimeoutExpired(["xcrun"], 15), FileNotFoundError("x"), PermissionError("x")):
            with self.subTest(type(error).__name__):
                system, _ = self.read(raises={"spawn": error})
                self.assertEqual((None, [], None), (system["primary"], system["languages"], system["locale"]))

    def test_the_region_is_only_reported_when_it_has_the_shape_of_one(self):
        for text, locale in (("ja_JP\n", "ja_JP"), ("en_US@rg=jpzzzz\n", "en_US@rg=jpzzzz"), ("ja_JP@calendar=japanese;numbers=jpan\n", "ja_JP@calendar=japanese;numbers=jpan"),
                             ("ja JP\n", None), ("ja_JP\nx\n", None), ("", None), ("x", None), ("a" * 80, None), ("$(id)", None), ("ja_JP`id`", None)):
            with self.subTest(text):
                system, _ = self.read(system_locale=text)
                self.assertEqual(locale, system["locale"])

    def test_an_unreadable_region_does_not_hide_the_language(self):
        system, _ = self.read(system_locale="")
        self.assertEqual(("ja-JP", None), (system["primary"], system["locale"]))


class SystemRelationTests(unittest.TestCase):
    def test_how_the_simulators_language_relates_to_the_one_asked_for(self):
        for primary, asked, relation in (
                ("ja-JP", "ja-JP", "same"), ("ja-JP", "ja", "same"), ("ja", "ja-JP", "same"), ("en-US", "en", "same"), ("en", "en-GB", "same"),
                ("zh-Hans-CN", "zh-Hans", "same"), ("zh-Hans", "zh-Hans-CN", "same"), ("JA-jp", "ja-JP", "same"),
                ("en-US", "en-GB", "other_variant"), ("en-JP", "en-US", "other_variant"), ("zh-Hans", "zh-Hant", "other_variant"),
                ("zh-Hans-CN", "zh-Hant-TW", "other_variant"), ("pt-BR", "pt-PT", "other_variant"), ("es-419", "es-MX", "other_variant"),
                ("zh-Hans-CN", "zh-CN", "other_variant"),
                ("ja-JP", "en-US", "different"), ("en-US", "ja", "different"), ("zh-Hans", "ja-JP", "different"), ("fr", "fil", "different"),
                ("es", "en", "different"),
                (None, "ja-JP", "unknown"), (None, "en", "unknown")):
            with self.subTest(f"{primary} / {asked}"):
                self.assertEqual(relation, device_capture.system_relation(primary, asked))


class SystemLanguageShotTests(Languages):
    def test_the_system_language_is_read_before_anything_is_changed(self):
        fake = self.fake()
        self.go(fake, tidy=True)
        subs = fake.subs()
        first_change = min(subs.index(("status_bar", "list")), subs.index(("launch", None)))
        reads = [number for number, (argv, _) in enumerate(fake.calls) if argv[2] == "spawn" and argv[4] == "defaults"]
        self.assertEqual(2, len(reads))
        self.assertTrue(all(number < first_change for number in reads))
        self.assertGreater(min(reads), subs.index(("get_app_container", None)))

    def test_only_two_settings_are_read_and_nothing_is_written_in_any_kind_of_run(self):
        for number, kwargs in enumerate(({}, {"language": TWO}, {"language": "ja-JP", "tidy": True})):
            fake = self.fake()
            with self.subTest(kwargs):
                self.go(fake, out=self.root / f"run{number}", **kwargs)
                self.assertEqual([["defaults", "read", "NSGlobalDomain", "AppleLanguages"], ["defaults", "read", "NSGlobalDomain", "AppleLocale"]],
                                 fake.defaults_calls())
                allowed = {"list", "spawn", "get_app_container", "launch", "io"} | ({"status_bar"} if kwargs.get("tidy") else set())
                self.assertEqual(allowed, {name for name, _ in fake.subs()})

    def test_a_shot_without_a_language_reads_nothing_of_the_simulators_settings(self):
        fake = self.fake()
        result = self.run_shot(fake, app=APP)
        self.assertEqual([], fake.defaults_calls())
        self.assertNotIn("system_language", result)

    def test_a_language_the_app_does_not_ship_is_refused_before_the_settings_are_read(self):
        fake = self.fake()
        with self.assertRaisesRegex(ValueError, "入っていない"):
            self.go(fake, language="fr", require_system_language=True)
        self.assertEqual([], fake.defaults_calls())

    def test_the_result_names_the_system_language_and_how_it_relates(self):
        result = self.go(self.fake())
        self.assertEqual({"primary": "ja-JP", "languages": ["ja-JP", "en-JP"], "locale": "ja_JP",
                          "requested": [{"language": "ja-JP", "relation": "same"}], "required": False}, result["system_language"])

    def test_the_same_language_says_the_system_screens_should_follow_and_that_nothing_was_changed(self):
        notes = " ".join(self.go(self.fake())["notes"])
        for word in ("シミュレータ本体の言語は変えていません（本体の言語: 「ja-JP」）", "指定した言語と同じなので", "システムの画面も同じ言語のはず", "撮った画像で確かめてください"):
            self.assertIn(word, notes)
        self.assertNotIn("元の言語のまま", notes)
        self.assertNotIn("--require-system-language", notes)

    def test_another_language_says_the_system_screens_stay_as_they_are_and_how_to_get_them_right(self):
        result = self.go(self.fake(), language="en-US")
        self.assertEqual([{"language": "en-US", "relation": "different"}], result["system_language"]["requested"])
        notes = " ".join(result["notes"])
        for word in ("シミュレータ本体の言語は変えていません（本体の言語: 「ja-JP」）", "「en-US」 は本体の言語と違う", "システムの画面は本体の言語のままです",
                     "言語ごとにシミュレータを用意", "`--device`", "`--require-system-language`"):
            self.assertIn(word, notes)

    def test_the_same_language_in_another_script_or_region_is_not_taken_for_the_same(self):
        result = self.go(self.fake(system_languages=defaults_array("en-US")), language="en-GB")
        self.assertEqual([{"language": "en-GB", "relation": "other_variant"}], result["system_language"]["requested"])
        notes = " ".join(result["notes"])
        self.assertIn("「en-GB」 は本体の言語と同じ言語ですが、字体や地域の書き方が違います", notes)
        self.assertIn("本体の言語: 「en-US」", notes)
        self.assertNotIn("指定した言語と同じなので", notes)

    def test_a_run_of_several_languages_says_which_ones_follow_and_which_do_not(self):
        result = self.go(self.fake(system_languages=defaults_array("ja-JP")), language=["ja-JP", "en-US", "pt-BR"], out=self.root / "many")
        self.assertEqual(["same", "different", "different"], [entry["relation"] for entry in result["system_language"]["requested"]])
        notes = " ".join(result["notes"])
        self.assertIn("「ja-JP」 は本体の言語と同じなので", notes)
        self.assertIn("「en-US」、「pt-BR」 は本体の言語と違う", notes)
        self.assertEqual(1, notes.count("シミュレータ本体の言語は変えていません"))

    def test_a_system_language_that_cannot_be_read_does_not_stop_the_shot_and_the_note_says_so(self):
        result = self.go(self.fake(defaults_code=1))
        self.assertEqual({"primary": None, "languages": [], "locale": None, "requested": [{"language": "ja-JP", "relation": "unknown"}],
                          "required": False}, result["system_language"])
        # The whole note, so that nothing is claimed about the system's screens that was not read.
        self.assertIn("シミュレータ本体の言語は変えていません。本体の言語を読めなかったため、指定した言語と同じかは確かめていません。"
                      "キーボードや権限のダイアログなど、システムの画面は本体の言語のままです。", result["notes"])
        self.assertTrue((self.out / "01.png").is_file())

    def test_without_the_flag_a_language_that_is_not_the_systems_is_shot_all_the_same(self):
        fake = self.fake(system_languages=defaults_array("en-US"))
        result = self.go(fake)
        self.assertTrue((self.out / "01.png").is_file())
        self.assertEqual(["(ja-JP)"], [args[1] for args in fake.launch_args() if args][:1])
        self.assertFalse(result["system_language"]["required"])


class RequireSystemLanguageTests(Languages):
    def refused_before_a_change(self, pattern, fake, **kwargs):
        """A refusal that came after the checks that read and before everything that changes: the app was not restarted,
        the status bar was not touched, and no folder was made."""
        with self.assertRaisesRegex(ValueError, pattern) as caught:
            self.go(fake, require_system_language=True, **kwargs)
        self.assertEqual([("list", None), ("spawn", None), ("get_app_container", None), ("spawn", None), ("spawn", None)], fake.subs())
        self.assertEqual(0, fake.launched)
        self.assertEqual(0, fake.shots)
        self.assertFalse(self.out.exists())
        self.sleep.assert_not_called()
        return str(caught.exception)

    def test_the_language_that_is_the_systems_is_shot_and_the_result_says_it_was_required(self):
        result = self.go(self.fake(), require_system_language=True)
        self.assertTrue((self.out / "01.png").is_file())
        self.assertTrue(result["system_language"]["required"])
        self.assertEqual("same", result["system_language"]["requested"][0]["relation"])

    def test_a_shorter_or_longer_way_of_writing_the_systems_language_is_accepted(self):
        for system, asked in (("ja-JP", "ja"), ("zh-Hans-CN", "zh-Hans"), ("en", "en-US"), ("pt-BR", "pt-BR")):
            with self.subTest(system, asked=asked):
                self.go(self.fake(system_languages=defaults_array(system)), language=asked, require_system_language=True, out=self.root / f"{system}-{asked}")

    def test_another_language_stops_everything_before_any_change(self):
        fake = self.fake()
        text = self.refused_before_a_change("撮りませんでした", fake, language="en-US", tidy=True)
        for word in ("「ja-JP」", "「en-US」", "違う言語です", "--require-system-language", "このコマンドは本体の言語を変えません", "`--device`"):
            self.assertIn(word, text)

    def test_the_same_language_in_another_script_or_region_stops_too_and_says_how_to_write_it(self):
        fake = self.fake(system_languages=defaults_array("en-US"))
        text = self.refused_before_a_change("撮りませんでした", fake, language="en-GB")
        for word in ("「en-US」", "「en-GB」", "字体や地域の書き方が違います", "本体の書き方（「en-US」）に合わせて --language を指定する"):
            self.assertIn(word, text)

    def test_a_system_language_that_cannot_be_read_stops_too(self):
        text = self.refused_before_a_change("読めなかったため", self.fake(defaults_code=1))
        self.assertIn("確かめられず、撮りませんでした", text)

    def test_the_status_bar_and_the_app_are_untouched_when_it_stops(self):
        fake = self.fake()
        self.refused_before_a_change("撮りませんでした", fake, language="zh-Hans", tidy=True)
        self.assertNotIn(("status_bar", "list"), fake.subs())
        self.assertNotIn(("status_bar", "override"), fake.subs())
        self.assertNotIn(("status_bar", "clear"), fake.subs())

    def test_it_means_nothing_without_a_language_and_not_with_several(self):
        for kwargs, pattern in (({"language": None}, "--language と一緒"), ({"language": []}, "--language と一緒"),
                                ({"language": TWO}, "言語を1つだけ"), ({"language": ["ja-JP", "ja-jp"]}, "重複|言語を1つだけ")):
            fake = self.fake()
            with self.subTest(kwargs), self.assertRaisesRegex(ValueError, pattern):
                self.run_shot(fake, app=APP, relaunch=False if kwargs["language"] is None else True, require_system_language=True, **kwargs)
            self.assertEqual([], fake.calls)
            self.assertFalse(self.out.exists())

    def test_it_is_a_word_for_the_language_run_and_does_not_change_what_the_other_options_need(self):
        fake = self.fake()
        with self.assertRaisesRegex(ValueError, "--relaunch"):
            self.run_shot(fake, app=APP, language="ja-JP", relaunch=False, require_system_language=True)
        self.assertEqual([], fake.calls)

    def test_the_plan_remembers_the_flag(self):
        self.assertFalse(device_capture.check_language_options("ja", True, None, None, APP)["require_system"])
        self.assertTrue(device_capture.check_language_options("ja", True, None, None, APP, True)["require_system"])
        self.assertTrue(device_capture.check_language_options("ja", True, None, None, APP, require_system=True)["require_system"])


class SystemLanguageCommandTests(Languages):
    def call(self, **kwargs):
        options = {"device_action": "shot", "device": UDID, "out": str(self.out), "app": APP, "clean_status_bar": False,
                   "language": "en-US", "relaunch": True, "locale": None, "wait": None, "open_url": None, "open_wait": None}
        with database(self.workspace) as db:
            return execute(self.workspace, db, argparse.Namespace(command="device-capture", **{**options, **kwargs}))

    def test_the_command_passes_the_flag_on(self):
        fake = self.fake()
        with patch("device_capture.subprocess.run", fake), self.assertRaisesRegex(ValueError, "撮りませんでした"):
            self.call(require_system_language=True)
        self.assertEqual(0, fake.launched)

    def test_a_command_line_without_the_flag_is_as_before(self):
        fake = self.fake()
        with patch("device_capture.subprocess.run", fake):
            taken = self.call()["device_capture"]
        self.assertFalse(taken["system_language"]["required"])
        self.assertEqual("different", taken["system_language"]["requested"][0]["relation"])
        self.assertEqual(2, fake.launched)

    def test_the_flag_given_as_false_is_the_same_as_not_given(self):
        with patch("device_capture.subprocess.run", self.fake()):
            taken = self.call(require_system_language=False)["device_capture"]
        self.assertFalse(taken["system_language"]["required"])


if __name__ == "__main__":
    unittest.main()
