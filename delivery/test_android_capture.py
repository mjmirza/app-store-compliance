import argparse
import hashlib
import io
import json
import os
import re
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from datetime import date
from functools import lru_cache
from pathlib import Path
from unittest.mock import patch

import android_capture
import device_capture
import play_sizes
from android_capture import allowed_shape, valid_package, valid_serial
from assets import inspect_images
from launchtower import database, execute

PNG = b"\x89PNG\r\n\x1a\n"
ADB = "/fake/sdk/platform-tools/adb"
AAPT2 = "/fake/sdk/build-tools/36.0.0/aapt2"
TOOL = {"path": Path(AAPT2), "build_tools": "36.0.0"}
BASE = "/data/app/~~AbC-12_x==/com.example.sample-XyZ_9-q==/base.apk"
SPLIT_JA = BASE.replace("base.apk", "split_config.ja.apk")
EMULATOR = "emulator-5554"
PHONE = "R5CT123ABCD"
APP = "com.example.sample"
ROOMY = (1080, 2400)  # Inside the phone range and the tablet range of data/store-play-screenshot-rules.json.
STANDARD = object()
NOT_CHECKED = {"app_languages": None, "app_languages_check": {"state": "unchecked", "reason": "no_aapt2", "message": android_capture.NOT_READ["no_aapt2"]}}
UNCHECKED_ITEM = {"app_language": "unchecked", "matched_locale": None}


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(width, height, color=2):
    data = PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0))
    return data + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b"")


@lru_cache(maxsize=None)
def real_png(width, height, color=2, shade=None):
    """A PNG with pixels to read: the top half white and the bottom half black, or with `shade` (0-255) one grey all over."""
    step = 3 if color == 2 else 4
    def row(value):
        return b"\x00" + (bytes([value] * 3) + (b"\xff" if step == 4 else b"")) * width
    top, bottom = (row(255), row(0)) if shade is None else (row(shade), row(shade))
    body = top * (height // 2) + bottom * (height - height // 2)
    return PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(body)) + chunk(b"IEND", b"")


@lru_cache(maxsize=None)
def distinct_png(index, color=2):
    """A varied picture (white above, black below) that differs from every other `index` in one row, as pictures of two
    languages differ in their text."""
    step = 3 if color == 2 else 4
    def row(value):
        return b"\x00" + (bytes([value] * 3) + (b"\xff" if step == 4 else b"")) * ROOMY[0]
    half = ROOMY[1] // 2
    body = row(255) * (half - 1) + row(10 + index) + row(0) * (ROOMY[1] - half)
    return PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", ROOMY[0], ROOMY[1], 8, color, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(body)) + chunk(b"IEND", b"")


LISTING = """List of devices attached
emulator-5554          device product:sdk_gphone64_arm64 model:sdk_gphone64_arm64 device:emu64a transport_id:1
R5CT123ABCD            device usb:1-1 product:phone_x model:Phone_X device:phone_xr transport_id:2
0123456789ABCDEF       unauthorized usb:1-2 transport_id:3
emulator-5556          offline transport_id:4
????????????           no permissions (user in plugdev group; are your udev rules wrong?); usb:1-3
192.168.0.5:5555       device product:x model:Y device:z transport_id:5

"""


def listing(*rows):
    return "List of devices attached\n" + "".join(f"{serial:<22} {state}\n" for serial, state in rows) + "\n"


class FakeAdb:
    """A stand-in for subprocess.run that answers like adb and keeps every call. `rows` are the (serial, state) pairs that
    `devices -l` lists; `props` answers `getprop`; `pids` and `pid_code` answer `pidof`; `picture` is what `screencap` writes
    (None writes nothing) and `screencap_code` its exit code; `raises` maps the first word of a call to an exception.

    It also keeps the per-app languages the device holds (`locales`, package -> tags) and changes them like `cmd locale` does:
    `picture_for(tags)` gives the picture for the languages the app has when the picture is taken (instead of `picture`);
    `set_code(n, tags)` is the exit code of the n-th set (default 0); `ignore_set` (a flag, or a function of the set's number) makes the
    device take a set and keep the old value; `readback(package, tags)` changes what a get prints; `get_text` fixes the whole answer of a get; `on_screencap` runs
    when the picture is taken; `pids_after_set` and `pid_code_after_set` are what `pidof` answers once a set was made.

    And it plays SystemUI's demo mode as its source and the emulator show it: `demo_setting` is what `settings get` prints for
    sysui_demo_allowed (None prints `null`); a broadcast is acted on only while SystemUI sees the setting allowed, and any command
    but `exit` enters; putting the setting back does not end the demo mode. `in_demo` starts it in the demo mode; `allowed_lag`
    is how many dumps SystemUI takes to see a new setting; `ignore_enter`/`ignore_exit` make it not act on those (a flag, or a
    function of how many of that kind came before); `broadcast_code`, `broadcast_text`, `settings_code` (a function of the
    words after `settings`) and `dump_text` change the answers; `keep_setting` (a function of those words) makes a put or a
    delete answer as if it worked and change nothing; `on_demo` runs at each broadcast with its command.

    For the app's language list (stage A5) it keeps the app's APK files (`apks`, path -> the `locales:` line aapt2 prints for
    it, or None for no such line): `pm path` lists them (`pm_text` and `pm_code` replace the answer), `stat` gives the size of
    the bytes `exec-out cat` writes (`stat_text` replaces it, `cat_code` and `cat_short` spoil the copy, `on_cat` runs during
    it), and the aapt2 at AAPT2 reads the copy back (`aapt2_code`, `aapt2_raises`, `aapt2_text` replace its answer)."""
    def __init__(self, rows=((EMULATOR, "device"),), client=41, build="36.0.2-14143358", props=None, pids=f"4242\n", pid_code=0,
                 picture=STANDARD, screencap_code=0, screencap_error="", raises=None, devices_text=None, locales=None, set_code=None,
                 ignore_set=False, readback=None, get_text=None, on_screencap=None, pids_after_set=None, pid_code_after_set=0,
                 picture_for=None, apks=None, pm_text=None, pm_code=0, stat_text=None, cat_code=0, cat_short=False, on_cat=None,
                 aapt2_code=0, aapt2_raises=None, aapt2_text=None, demo_setting=None, in_demo=False, allowed_lag=0,
                 ignore_enter=False, ignore_exit=False, broadcast_code=0, broadcast_text=None, settings_code=None, dump_text=None,
                 on_demo=None, keep_setting=None):
        self.rows, self.client, self.build = rows, client, build
        self.props = {"sys.boot_completed": "1", "ro.build.version.sdk": "35", "ro.kernel.qemu": "1", **(props or {})}
        self.pids, self.pid_code = pids, pid_code
        self.picture = real_png(*ROOMY) if picture is STANDARD else picture
        self.screencap_code, self.screencap_error, self.raises = screencap_code, screencap_error, raises or {}
        self.devices_text = devices_text
        self.locales = {APP: [], **(locales or {})}
        self.set_code, self.ignore_set, self.readback, self.get_text = set_code or (lambda n, tags: 0), ignore_set, readback, get_text
        self.on_screencap, self.pids_after_set, self.pid_code_after_set = on_screencap, pids_after_set, pid_code_after_set
        self.picture_for = picture_for
        self.apks = {BASE: "'--_--' 'ja'"} if apks is None else apks
        self.pm_text, self.pm_code, self.stat_text, self.cat_code, self.cat_short, self.on_cat = pm_text, pm_code, stat_text, cat_code, cat_short, on_cat
        self.aapt2_code, self.aapt2_raises, self.aapt2_text = aapt2_code, aapt2_raises, aapt2_text
        self.sets, self.shot_with = [], []
        self.calls = []
        self.demo_setting, self.in_demo, self.allowed_lag = demo_setting, in_demo, allowed_lag
        self.sysui_allowed = self.allowed(demo_setting)
        self.ignore_enter, self.ignore_exit, self.on_demo = ignore_enter, ignore_exit, on_demo
        self.broadcast_code, self.broadcast_text, self.dump_text = broadcast_code, broadcast_text, dump_text
        self.settings_code = settings_code or (lambda words: 0)
        self.keep_setting = keep_setting or (lambda words: False)
        self.demo_sent, self.demo_at_shot, self.lag_left = [], [], 0

    @staticmethod
    def allowed(value):
        return value is not None and value != "0"

    def ignored(self, flag, command):
        count = sum(1 for sent in self.demo_sent[:-1] if sent == command)
        return flag(count) if callable(flag) else flag

    def demo_call(self, args, done):
        """settings, dumpsys and am broadcast for the demo mode, or None for another call."""
        if args[2:4] == ["shell", "settings"]:
            words = args[4:]
            code = self.settings_code(words)
            if code:
                return done(code, "")
            if words[0] == "get":
                return done(0, ("null" if self.demo_setting is None else self.demo_setting) + "\n")
            before = self.demo_setting
            if self.keep_setting(words):
                return done(0, "Deleted 1 rows\n" if words[0] == "delete" else "")
            self.demo_setting = None if words[0] == "delete" else words[3]
            if self.allowed(self.demo_setting) != self.sysui_allowed:
                self.lag_left = self.allowed_lag
                if not self.lag_left:
                    self.sysui_allowed = self.allowed(self.demo_setting)
            return done(0, f"Deleted {0 if before is None else 1} rows\n" if words[0] == "delete" else "")
        if args[2:] == android_capture.DEMO_DUMP:
            if self.lag_left:
                self.lag_left -= 1
                if not self.lag_left:
                    self.sysui_allowed = self.allowed(self.demo_setting)
            if self.dump_text is not None:
                return done(0, self.dump_text)
            return done(0, "SERVICE com.android.systemui/.SystemUIService 317b2f5 pid=925 user=0\n  Client:\n\n    DemoModeController:\n"
                           f"    DemoModeController state -\n      isInDemoMode={str(self.in_demo).lower()}\n"
                           f"      isDemoModeAllowed={str(self.sysui_allowed).lower()}\n      receivers=[StatusBarDemoMode]\n")
        if args[2:7] == ["shell", "am", "broadcast", "-a", android_capture.DEMO_ACTION]:
            command = args[9]
            self.demo_sent.append(command)
            if self.on_demo is not None:
                self.on_demo(command)
            if self.sysui_allowed:
                if command == "exit":
                    if not self.ignored(self.ignore_exit, "exit"):
                        self.in_demo = False
                elif not (command == "enter" and self.ignored(self.ignore_enter, "enter")):
                    self.in_demo = True
            text = self.broadcast_text if self.broadcast_text is not None else \
                "Broadcasting: Intent { act=com.android.systemui.demo flg=0x400000 (has extras) }\nBroadcast completed: result=0\n"
            return done(self.broadcast_code, text)
        return None

    @staticmethod
    def content(path):
        return f"APK {path}".encode()

    def badging(self, argv, kwargs):
        """What the SDK's aapt2 prints for a copy: the copy is read, so a file that was not written or was spoiled is noticed."""
        if self.aapt2_raises is not None:
            raise self.aapt2_raises
        data = Path(argv[3]).read_bytes()
        path = next((path for path in self.apks if self.content(path) == data), None)
        line = self.apks.get(path)
        text = self.aapt2_text if self.aapt2_text is not None else (
            "package: name='com.example.sample'\n" + (f"locales: {line}\n" if line is not None else "") + "densities: '160'\n")
        code = self.aapt2_code if path is not None else 1
        return subprocess.CompletedProcess(argv, code, text.encode(), b"" if code == 0 else b"error: failed opening zip")

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        if argv[0] == AAPT2:
            return self.badging(argv, kwargs)
        args = argv[5:]
        key = args[2] if args[:1] == ["-s"] else args[0]
        if key in self.raises:
            raise self.raises[key]
        done = lambda code=0, out="", err="": subprocess.CompletedProcess(argv, code, out.encode() if kwargs.get("stdout") == subprocess.PIPE else None, err.encode())
        if args == ["version"]:
            return done(0, f"Android Debug Bridge version 1.0.{self.client}\nVersion {self.build}\nInstalled as {ADB}\nRunning on Darwin 27.2.0 (arm64)\n")
        if args == ["devices", "-l"]:
            return done(0, self.devices_text if self.devices_text is not None else listing(*self.rows))
        if args[2:4] == ["shell", "getprop"]:
            return done(0, self.props[args[4]] + "\n")
        if args[2:4] == ["shell", "pidof"]:
            if self.sets and self.pids_after_set is not None:
                return done(self.pid_code_after_set, self.pids_after_set)
            return done(self.pid_code, self.pids)
        if args[2:6] == ["shell", "cmd", "locale", "get-app-locales"]:
            package = args[6]
            if self.get_text is not None:
                return done(0, self.get_text)
            if package not in self.locales:
                return done(0, f"Unknown package {package} for userId 0\n")
            tags = self.readback(package, self.locales[package]) if self.readback else self.locales[package]
            return done(0, f"Locales for {package} for user 0 are [{','.join(tags)}]\n")
        if args[2:6] == ["shell", "cmd", "locale", "set-app-locales"]:
            package, tags, number = args[6], (args[8].split(",") if len(args) > 7 else []), len(self.sets)
            code = self.set_code(number, tags)
            self.sets.append((package, tags))
            if package not in self.locales:
                return done(0, f"Unknown package {package} for userId 0\n")
            ignored = self.ignore_set(number) if callable(self.ignore_set) else self.ignore_set
            if code == 0 and not ignored:
                self.locales[package] = tags
            return done(code, "")
        demo = self.demo_call(args, done)
        if demo is not None:
            return demo
        if args[2:] == ["exec-out", "screencap", "-p"]:
            self.shot_with.append(list(self.locales.get(APP, [])))
            self.demo_at_shot.append(self.in_demo)
            if self.on_screencap is not None:
                self.on_screencap()
            picture = self.picture_for(list(self.locales.get(APP, []))) if self.picture_for else self.picture
            if picture is not None and self.screencap_code == 0:
                kwargs["stdout"].write(picture)
            return done(self.screencap_code, "", self.screencap_error)
        if args[2:5] == ["shell", "pm", "path"]:
            text = "".join(f"package:{path}\n" for path in self.apks) if self.pm_text is None else self.pm_text
            return done(self.pm_code, text)
        if args[2:6] == ["shell", "stat", "-c", "%s"]:
            if self.stat_text is not None:
                return done(0, self.stat_text)
            return done(0, f"{len(self.content(args[6]))}\n") if args[6] in self.apks else done(1, "", f"stat: '{args[6]}': No such file or directory")
        if args[2:4] == ["exec-out", "cat"]:
            if self.on_cat is not None:
                self.on_cat(kwargs["stdout"])
            data = self.content(args[4])
            kwargs["stdout"].write(data[:-1] if self.cat_short else data)
            return done(self.cat_code, "")
        raise AssertionError(f"unexpected adb call {args}")

    def args(self):
        """The arguments of every adb call, after the program and the fixed server address."""
        return [argv[5:] for argv, _ in self.calls if argv[0] != AAPT2]

    def aapt2_calls(self):
        return [(argv, kwargs) for argv, kwargs in self.calls if argv[0] == AAPT2]


class FakeConnection:
    def __init__(self, reply):
        self.reply, self.sent = reply, []

    def __enter__(self):
        return self

    def __exit__(self, *error):
        return False

    def settimeout(self, seconds):
        pass

    def sendall(self, data):
        self.sent.append(data)

    def makefile(self, mode):
        return io.BytesIO(self.reply)


def server_reply(version=41):
    return b"OKAY0004" + f"{version:04x}".encode()


def running_server(version=41):
    return patch("android_capture.socket.create_connection", return_value=FakeConnection(server_reply(version)))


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

    def run_shot(self, fake, server=41, aapt2=None, **kwargs):
        """One shot against the fake adb. The SDK's aapt2 is never the one on this Mac: none by default, so the app's languages
        are not read, or the fake one when `aapt2` is given. The temporary folder for the APK copies is inside this test's own
        folder, so a copy that is not removed never stays behind in this Mac's temporary folder."""
        options = dict(serial=EMULATOR, out=self.out, app=None, workspace=self.workspace, root=self.playbook)
        (self.root / "tmp").mkdir(exist_ok=True)
        with patch("android_capture.find_adb", return_value=Path(ADB)), patch("android_capture.subprocess.run", fake), running_server(server), \
                patch("android_capture.find_aapt2", return_value=aapt2), patch.object(tempfile, "tempdir", str(self.root / "tmp")):
            return android_capture.shot(**{**options, **kwargs})


class InputTests(unittest.TestCase):
    def test_serials_are_what_adb_prints_and_never_start_with_a_dash(self):
        for good in (EMULATOR, PHONE, "192.168.0.5:5555", "adb-R5CT123ABCD-AbCdEf._adb-tls-connect._tcp", "0123456789ABCDEF"):
            self.assertTrue(valid_serial(good), good)
        for bad in ("", "-s", "--help", "-e", EMULATOR + "\n", EMULATOR + " ", "a b", "$(id)", f"{EMULATOR};reboot", "a/b", "a*", "????????????",
                    "x" * 129, None, 5, "０１２３", "émulator-5554"):
            self.assertFalse(valid_serial(bad), repr(bad))

    def test_package_names_are_dotted_words_and_nothing_else(self):
        for good in (APP, "com.android.settings", "a.b", "com.example.my_app2", "Com.Example.App"):
            self.assertTrue(valid_package(good), good)
        for bad in ("", "app", "com..example", ".com.example", "com.example.", "com.example-app.x", "1com.example", "com.1example",
                    "com.example.app\n", "com.example.app ", "com.example;id", "com.example/app", "$(id).x", None, 7,
                    "com." + "a" * 252, "com.exämple"):
            self.assertFalse(valid_package(bad), repr(bad))
        self.assertTrue(valid_package("com." + "a" * 251))

    def test_an_emulator_is_told_from_a_phone_by_its_serial_and_the_ports_an_emulator_has(self):
        for serial in ("emulator-5554", "emulator-5556", "emulator-5682", "emulator-5584"):
            self.assertEqual("emulator", android_capture.kind_of(serial), serial)
        for serial in (PHONE, "emulator-5555", "emulator-5552", "emulator-5684", "emulator-9999", "emulator-55540", "xemulator-5554",
                       "emulator-5554x", "192.168.0.5:5555"):
            self.assertEqual("physical", android_capture.kind_of(serial), serial)


class ShapeTests(unittest.TestCase):
    def test_exactly_the_calls_the_module_makes_are_allowed(self):
        for args in (["version"], ["devices", "-l"], ["-s", EMULATOR, "exec-out", "screencap", "-p"],
                     ["-s", PHONE, "shell", "getprop", "ro.build.version.sdk"], ["-s", PHONE, "shell", "getprop", "sys.boot_completed"],
                     ["-s", EMULATOR, "shell", "pidof", APP]):
            self.assertTrue(allowed_shape(args), args)

    def test_the_locale_calls_are_allowed_only_in_these_forms(self):
        s = ["-s", EMULATOR, "shell", "cmd", "locale"]
        for args in ([*s, "get-app-locales", APP], [*s, "set-app-locales", APP], [*s, "set-app-locales", APP, "--locales", "ja"],
                     [*s, "set-app-locales", APP, "--locales", "en-GB,ja"], [*s, "set-app-locales", APP, "--locales", "zh-Hans-CN"],
                     [*s, "set-app-locales", APP, "--locales", "ja-JP-u-fw-mon,en"],
                     [*s, "set-app-locales", APP, "--locales", ",".join(["ja"] * 20)], ["-s", PHONE, "shell", "cmd", "locale", "get-app-locales", APP]):
            self.assertTrue(allowed_shape(args), args)
        for args in ([*s], [*s, "get-app-locales"], [*s, "get-app-locales", APP, "extra"], [*s, "get-app-locales", "app"], [*s, "get-app-locales", "a;b.c"],
                     [*s, "get-app-locales", APP, "--user", "0"], [*s, "set-app-locales"], [*s, "set-app-locales", "app"],
                     [*s, "set-app-locales", APP, "--locales"], [*s, "set-app-locales", APP, "--locales", ""], [*s, "set-app-locales", APP, "ja"],
                     [*s, "set-app-locales", APP, "--locales", "ja", "extra"], [*s, "set-app-locales", APP, "--locale", "ja"],
                     [*s, "set-app-locales", APP, "--user", "0", "--locales", "ja"], [*s, "set-app-locales", APP, "--locales", "ja", "--user", "0"],
                     [*s, "set-app-locales", APP, "--delegate"], [*s, "set-app-locales", APP, "--locales", "ja,"],
                     [*s, "set-app-locales", APP, "--locales", ",ja"], [*s, "set-app-locales", APP, "--locales", "ja,,en"],
                     [*s, "set-app-locales", APP, "--locales", "ja;reboot"], [*s, "set-app-locales", APP, "--locales", "ja en"],
                     [*s, "set-app-locales", APP, "--locales", "ja\n"], [*s, "set-app-locales", APP, "--locales", "$(id)"],
                     [*s, "set-app-locales", APP, "--locales", "`id`"], [*s, "set-app-locales", APP, "--locales", "-ja"],
                     [*s, "set-app-locales", APP, "--locales", "j"], [*s, "set-app-locales", APP, "--locales", "ja_JP"],
                     [*s, "set-app-locales", APP, "--locales", "1a"], [*s, "set-app-locales", APP, "--locales", "ja-" + "a" * 9],
                     [*s, "set-app-locales", APP, "--locales", ",".join(["ja"] * 21)], [*s, "set-app-locales", APP, "--locales", "ja-" + "-".join(["a"] * 8)],
                     [*s, "set-app-locales", "a;b.c", "--locales", "ja"], [*s, "set-app-locales", APP, "--locales", None], [*s, "set-app-locales", APP, "--locales", 5],
                     [*s, "get-system-locales"], [*s, "set-system-locales", "ja"], [*s, "get-app-locales-all", APP],
                     ["-s", EMULATOR, "shell", "cmd", "package", "list"], ["-s", EMULATOR, "shell", "cmd", "activity", "force-stop", APP],
                     ["-s", EMULATOR, "shell", "cmd", "locale", "set-app-locales", APP, "--locales", "ja", "&&", "reboot"],
                     ["shell", "cmd", "locale", "get-app-locales", APP], ["-s", EMULATOR, "cmd", "locale", "get-app-locales", APP],
                     ["-s", EMULATOR, "shell", "locale", "get-app-locales", APP], ["-s", EMULATOR, "shell", "cmd", "get-app-locales", APP]):
            self.assertFalse(allowed_shape(args), args)

    def test_the_demo_mode_calls_are_allowed_only_in_these_forms(self):
        s, g = ["-s", EMULATOR, "shell"], ["-s", EMULATOR, "shell", "settings"]
        a = [*s, "am", "broadcast", "-a", "com.android.systemui.demo"]
        dump = [*s, "dumpsys", "activity", "service", "com.android.systemui/.SystemUIService", "DemoModeController"]
        allowed = [[*g, "get", "global", "sysui_demo_allowed"], [*g, "put", "global", "sysui_demo_allowed", "1"],
                   [*g, "put", "global", "sysui_demo_allowed", "0"], [*g, "delete", "global", "sysui_demo_allowed"], dump,
                   [*a, "-e", "command", "enter"], [*a, "-e", "command", "exit"], ["-s", PHONE, "shell", "settings", "get", "global", "sysui_demo_allowed"]]
        allowed += [[*a, *extras] for extras in android_capture.DEMO_TIDY]
        for args in allowed:
            self.assertTrue(allowed_shape(args), args)
        self.assertEqual(5, len(android_capture.DEMO_TIDY))
        refused = [[*g, "put", "global", "sysui_demo_allowed", value] for value in ("2", "true", "", "1 ", "1;reboot", "-1", None)]
        refused += [[*g, "get", "global", key] for key in ("sysui_tuner_demo_on", "adb_enabled", "sysui_demo_allowed;id")]
        refused += [[*g, "put", "global", "sysui_tuner_demo_on", "1"], [*g, "put", "global", "adb_enabled", "0"], [*g, "delete", "global", "adb_enabled"],
                    [*g, "put", "secure", "sysui_demo_allowed", "1"], [*g, "put", "system", "sysui_demo_allowed", "1"], [*g, "get", "secure", "sysui_demo_allowed"],
                    [*g, "list", "global"], [*g, "get", "global", "sysui_demo_allowed", "extra"], [*g, "get", "global"], [*g, "reset", "global", "sysui_demo_allowed"],
                    [*g, "delete", "global", "sysui_demo_allowed", "extra"], [*g, "put", "global", "sysui_demo_allowed", "1", "--user", "0"],
                    dump[:-1], [*dump, "extra"], [*dump[:-1], "StatusBarDemoMode"], [*s, "dumpsys", "activity"], [*s, "dumpsys"],
                    [*s, "dumpsys", "activity", "service", "com.android.systemui/.Other", "DemoModeController"],
                    a, [*a, "-e", "command"], [*a, "-e", "command", "clock"], [*a, "-e", "command", "clock", "-e", "hhmm", "1200"],
                    [*a, "-e", "command", "enter", "-e", "extra", "x"], [*a, "--es", "command", "enter"], [*a, "-e", "command", "bars", "-e", "mode", "opaque"],
                    [*a, "-e", "command", "network", "-e", "wifi", "show", "-e", "level", "4", "-e", "fully", "true"],
                    [*a, *android_capture.DEMO_TIDY[0], "-e", "x", "y"], [*a[:-1], "com.example.other", "-e", "command", "enter"],
                    [*s, "am", "broadcast", "-e", "command", "enter"], [*s, "am", "start", "-a", "com.android.systemui.demo", "-e", "command", "enter"],
                    [*s, "am", "broadcast", "-n", "com.android.systemui/.X", "-a", "com.android.systemui.demo", "-e", "command", "enter"],
                    ["shell", "settings", "get", "global", "sysui_demo_allowed"], ["shell", "am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command", "exit"],
                    ["-s", EMULATOR, "settings", "get", "global", "sysui_demo_allowed"], ["-s", EMULATOR, "exec-out", "settings", "get", "global", "sysui_demo_allowed"]]
        for args in refused:
            self.assertFalse(allowed_shape(args), args)

    def test_everything_else_is_refused(self):
        s = ["-s", EMULATOR]
        for args in ([], ["devices"], ["devices", "-l", "extra"], ["version", "-v"], ["install", "a.apk"], ["-s", EMULATOR, "install", "a.apk"],
                     [*s, "uninstall", APP], [*s, "push", "a", "/sdcard/a"], [*s, "pull", "/sdcard/a"], [*s, "reboot"], [*s, "root"],
                     ["connect", "192.168.0.5"], ["disconnect"], ["kill-server"], ["start-server"], ["emu", "kill"], [*s, "emu", "kill"],
                     [*s, "shell"], [*s, "shell", "id"], [*s, "shell", "rm", "-rf", "/sdcard"], [*s, "shell", "getprop"],
                     [*s, "shell", "getprop", "ro.serialno"], [*s, "shell", "getprop", "ro.build.version.sdk", "x"],
                     [*s, "shell", "pidof"], [*s, "shell", "pidof", APP, "extra"], [*s, "shell", "pidof", "a;reboot"],
                     [*s, "shell", "pidof", "-s", APP], [*s, "shell", "am", "start", APP],
                     [*s, "shell", "screencap", "-p"], [*s, "exec-out"], [*s, "exec-out", "screencap"], [*s, "exec-out", "screencap", "-p", "/sdcard/a.png"],
                     [*s, "exec-out", "screencap", "-d", "1", "-p"], [*s, "exec-out", "cat", "/sdcard/a"], ["exec-out", "screencap", "-p"],
                     ["shell", "getprop", "sys.boot_completed"], ["-e", "exec-out", "screencap", "-p"], ["-d", "exec-out", "screencap", "-p"],
                     ["-e", EMULATOR, "exec-out", "screencap", "-p"], ["-d", EMULATOR, "exec-out", "screencap", "-p"],
                     ["-S", EMULATOR, "exec-out", "screencap", "-p"], ["x", EMULATOR, "exec-out", "screencap", "-p"],
                     ["-t", "1", "exec-out", "screencap", "-p"], ["--serial", EMULATOR, "exec-out", "screencap", "-p"],
                     ["-s", "-e", "exec-out", "screencap", "-p"], ["-s", "", "exec-out", "screencap", "-p"], ["-s", "a b", "exec-out", "screencap", "-p"],
                     ["-H", "example.com", "devices", "-l"], ["-P", "5038", "devices", "-l"], ["-L", "tcp:1", "devices", "-l"],
                     ["devices", "-l", "-s", EMULATOR], ("devices", "-l"), "devices -l", None, [None], [5], ["devices", b"-l"]):
            self.assertFalse(allowed_shape(args), args)

    def test_the_source_never_uses_a_shell_and_never_starts_or_changes_a_device(self):
        source = Path(android_capture.__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"shell\s*=\s*True|os\.system|os\.popen|Popen|check_output|\bshlex\b", source))
        self.assertIsNone(re.search(r"""["'](install|uninstall|push|pull|reboot|root|connect|disconnect|kill-server|start-server|emu|remount|sideload)["']""", source))
        self.assertIsNone(re.search(r"os\.environ\[|ANDROID_SERIAL|ADB_SERVER_SOCKET", source.replace('environ[name]', '')))


class RunnerTests(unittest.TestCase):
    def test_a_call_that_is_not_an_allowed_shape_never_reaches_the_program(self):
        with patch("android_capture.subprocess.run") as run:
            for args in (["install", "a.apk"], ["-s", EMULATOR, "reboot"], ["kill-server"], ["start-server"], ["connect", "10.0.0.1"], [],
                         ["devices", "-l\0"], ["-s", EMULATOR + "\0", "exec-out", "screencap", "-p"], "devices", None):
                with self.subTest(args), self.assertRaises(ValueError):
                    android_capture.adb(Path(ADB), args, 10)
            for timeout in (0, -1, None, "10", 1.5, True):
                with self.subTest(timeout), self.assertRaises(ValueError):
                    android_capture.adb(Path(ADB), ["devices", "-l"], timeout)
            run.assert_not_called()

    def test_every_call_is_the_sdk_adb_at_a_fixed_server_address_with_a_list_a_timeout_and_no_shell(self):
        fake = FakeAdb()
        with patch("android_capture.subprocess.run", fake):
            android_capture.adb(Path(ADB), ["-s", EMULATOR, "shell", "getprop", "sys.boot_completed"], 15)
        argv, kwargs = fake.calls[0]
        self.assertEqual([ADB, "-H", "127.0.0.1", "-P", "5037", "-s", EMULATOR, "shell", "getprop", "sys.boot_completed"], argv)
        self.assertEqual(15, kwargs["timeout"])
        self.assertIs(False, kwargs["shell"])
        self.assertEqual(subprocess.DEVNULL, kwargs["stdin"])

    def test_the_environment_is_built_from_scratch_and_carries_nothing_that_could_pick_another_device_or_server(self):
        fake = FakeAdb()
        dirty = {"HOME": "/Users/someone", "PATH": "/opt/other:/usr/bin", "ANDROID_SERIAL": "emulator-5556", "ADB_SERVER_SOCKET": "tcp:other:5037",
                 "ANDROID_ADB_SERVER_ADDRESS": "other", "ANDROID_ADB_SERVER_PORT": "9", "ADB_TRACE": "all", "ANDROID_HOME": "/elsewhere"}
        with patch.dict("android_capture.os.environ", dirty, clear=True), patch("android_capture.subprocess.run", fake):
            android_capture.adb(Path(ADB), ["devices", "-l"], 15)
        self.assertEqual({"HOME": "/Users/someone", "PATH": "/usr/bin:/bin"}, fake.calls[0][1]["env"])

    def test_a_missing_adb_a_timeout_and_an_os_error_become_messages_without_a_trace(self):
        cases = ((FileNotFoundError("x"), "adbが見つかりません"), (subprocess.TimeoutExpired([ADB], 15), "15秒"), (PermissionError("x"), "adbが見つかりません"))
        for error, word in cases:
            with self.subTest(type(error).__name__), patch("android_capture.subprocess.run", side_effect=error), \
                    self.assertRaisesRegex(ValueError, word):
                android_capture.adb(Path(ADB), ["devices", "-l"], 15)


class FindAdbTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def sdk(self, name, mode=0o755):
        folder = self.root / name / "platform-tools"
        folder.mkdir(parents=True)
        program = folder / "adb"
        program.write_bytes(b"#!/bin/sh\n")
        program.chmod(mode)
        return self.root / name, program

    def test_the_first_sdk_that_has_an_adb_is_used_in_the_documented_order(self):
        home = self.root / "home"
        default = home / "Library" / "Android" / "sdk" / "platform-tools"
        default.mkdir(parents=True)
        (default / "adb").write_bytes(b"x")
        (default / "adb").chmod(0o755)
        first, first_adb = self.sdk("first")
        second, second_adb = self.sdk("second")
        self.assertEqual(first_adb, android_capture.find_adb({"ANDROID_HOME": str(first), "ANDROID_SDK_ROOT": str(second)}, home))
        self.assertEqual(second_adb, android_capture.find_adb({"ANDROID_SDK_ROOT": str(second)}, home))
        self.assertEqual(default / "adb", android_capture.find_adb({}, home))
        self.assertEqual(second_adb, android_capture.find_adb({"ANDROID_HOME": str(self.root / "none"), "ANDROID_SDK_ROOT": str(second)}, home))

    def test_the_path_is_never_searched(self):
        other, _ = self.sdk("elsewhere")
        with self.assertRaisesRegex(ValueError, "PATHは探しません"):
            android_capture.find_adb({"PATH": str(other / "platform-tools")}, self.root / "empty-home")

    def test_a_link_to_the_adb_is_followed_to_the_real_file(self):
        sdk, program = self.sdk("real")
        link = self.root / "linked" / "platform-tools"
        link.mkdir(parents=True)
        (link / "adb").symlink_to(program)
        self.assertEqual(program, android_capture.find_adb({"ANDROID_HOME": str(self.root / "linked")}, self.root / "h"))

    def test_a_file_that_cannot_be_trusted_as_the_sdk_adb_is_refused_with_the_reason(self):
        cases = (("実行できません", self.sdk("noexec", 0o644)[0]), ("書き込み権限が安全ではありません", self.sdk("groupw", 0o775)[0]),
                 ("書き込み権限が安全ではありません", self.sdk("otherw", 0o757)[0]))
        for word, sdk in cases:
            with self.subTest(sdk.name), self.assertRaisesRegex(ValueError, word):
                android_capture.find_adb({"ANDROID_HOME": str(sdk)}, self.root / "h")
        renamed = self.root / "renamed" / "platform-tools"
        renamed.mkdir(parents=True)
        (renamed / "tool").write_bytes(b"x")
        (renamed / "tool").chmod(0o755)
        (renamed / "adb").symlink_to(renamed / "tool")
        with self.assertRaisesRegex(ValueError, "adbという名前"):
            android_capture.find_adb({"ANDROID_HOME": str(self.root / "renamed")}, self.root / "h")
        folder = self.root / "folder" / "platform-tools" / "adb"
        folder.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "通常のファイル"):
            android_capture.find_adb({"ANDROID_HOME": str(self.root / "folder")}, self.root / "h")

    def test_nothing_found_says_where_it_looked(self):
        with self.assertRaisesRegex(ValueError, "見つかりません.*platform-tools"):
            android_capture.find_adb({"ANDROID_HOME": str(self.root / "none")}, self.root / "h")

    def test_an_adb_owned_by_someone_else_is_refused(self):
        sdk, _ = self.sdk("owned")
        with patch("android_capture.os.getuid", return_value=os.getuid() + 1000), self.assertRaisesRegex(ValueError, "安全ではありません"):
            android_capture.find_adb({"ANDROID_HOME": str(sdk)}, self.root / "h")


class ServerTests(unittest.TestCase):
    def check(self, fake, **server):
        with patch("android_capture.subprocess.run", fake), running_server(**server):
            return android_capture.check_server(Path(ADB))

    def test_a_server_of_the_same_version_is_accepted_and_the_adb_is_described(self):
        fake = FakeAdb()
        info = self.check(fake)
        self.assertEqual({"path": ADB, "protocol_version": 41, "version": "36.0.2-14143358"}, info)
        self.assertEqual([["version"]], fake.args())

    def test_the_server_is_asked_only_for_its_version(self):
        connection = FakeConnection(server_reply())
        with patch("android_capture.socket.create_connection", return_value=connection) as connect:
            self.assertEqual(41, android_capture.server_version())
        connect.assert_called_once_with(("127.0.0.1", 5037), timeout=2)
        self.assertEqual([b"000chost:version"], connection.sent)

    def test_no_server_is_reported_and_never_started(self):
        fake = FakeAdb()
        with patch("android_capture.subprocess.run", fake), patch("android_capture.socket.create_connection", side_effect=ConnectionRefusedError()), \
                self.assertRaisesRegex(ValueError, "起動しません.*start-server"):
            android_capture.check_server(Path(ADB))
        self.assertEqual([["version"]], fake.args())

    def test_a_server_of_another_version_is_refused_because_adb_would_replace_it(self):
        with self.assertRaisesRegex(ValueError, "版42.*版41.*入れ替え"):
            self.check(FakeAdb(), version=42)

    def test_an_answer_that_is_not_a_version_is_refused(self):
        for reply in (b"", b"FAIL0004", b"OKAY", b"OKAY0004zz", b"OKAY00ffab"):
            with self.subTest(reply), patch("android_capture.socket.create_connection", return_value=FakeConnection(reply)), \
                    self.assertRaisesRegex(ValueError, "版を読めませんでした"):
                android_capture.server_version()
        with patch("android_capture.socket.create_connection", side_effect=OSError("no route")), self.assertRaisesRegex(ValueError, "版を読めませんでした"):
            android_capture.server_version()

    def test_an_adb_whose_version_cannot_be_read_is_refused_before_the_server_is_asked(self):
        class Odd(FakeAdb):
            def __call__(self, argv, **kwargs):
                self.calls.append((list(argv), kwargs))
                return subprocess.CompletedProcess(argv, 0, b"something else\n", b"")
        with patch("android_capture.subprocess.run", Odd()), patch("android_capture.socket.create_connection") as connect, \
                self.assertRaisesRegex(ValueError, "adbの版を読めませんでした"):
            android_capture.check_server(Path(ADB))
        connect.assert_not_called()


class ListTests(unittest.TestCase):
    def listed(self, fake, **server):
        with patch("android_capture.find_adb", return_value=Path(ADB)), patch("android_capture.subprocess.run", fake), running_server(**server):
            return android_capture.list_devices()

    def test_the_connected_devices_are_listed_with_their_state_and_kind(self):
        result = self.listed(FakeAdb(devices_text=LISTING))
        by_serial = {item["serial"]: item for item in result["devices"]}
        self.assertEqual(5, result["count"])
        self.assertEqual({"emulator-5554", "emulator-5556", "R5CT123ABCD", "0123456789ABCDEF", "192.168.0.5:5555"}, set(by_serial))
        emulator = by_serial["emulator-5554"]
        self.assertEqual(("device", "emulator", True, False), (emulator["state"], emulator["kind"], emulator["usable"], emulator["needs_allow_physical"]))
        self.assertEqual(("sdk_gphone64_arm64", "emu64a"), (emulator["model"], emulator["device"]))
        phone = by_serial["R5CT123ABCD"]
        self.assertEqual(("device", "physical", True, True, "Phone_X"), (phone["state"], phone["kind"], phone["usable"], phone["needs_allow_physical"], phone["model"]))
        self.assertEqual("unauthorized", by_serial["0123456789ABCDEF"]["state"])
        self.assertFalse(by_serial["0123456789ABCDEF"]["usable"])
        self.assertEqual("offline", by_serial["emulator-5556"]["state"])
        self.assertEqual(["emulator", "emulator", "physical", "physical", "physical"], [item["kind"] for item in result["devices"]])
        self.assertEqual({"path": ADB, "protocol_version": 41, "version": "36.0.2-14143358"}, result["adb"])

    def test_a_row_with_a_serial_adb_does_not_print_properly_is_left_out(self):
        result = self.listed(FakeAdb(devices_text=LISTING))
        self.assertNotIn("????????????", json.dumps(result))

    def test_text_before_the_header_and_blank_lines_are_ignored(self):
        text = "* daemon not running; starting now at tcp:5037\n* daemon started successfully\n" + listing((EMULATOR, "device"))
        self.assertEqual([EMULATOR], [item["serial"] for item in self.listed(FakeAdb(devices_text=text))["devices"]])

    def test_no_device_says_so_and_how_to_get_one(self):
        result = self.listed(FakeAdb(rows=()))
        self.assertEqual(0, result["count"])
        self.assertTrue(any("見ている端末がありません" in note for note in result["notes"]))

    def test_the_notes_say_a_phone_needs_the_flag_and_a_device_that_is_not_ready_cannot_be_taken(self):
        notes = " ".join(self.listed(FakeAdb(devices_text=LISTING))["notes"])
        self.assertIn("--allow-physical", notes)
        self.assertIn("unauthorized", notes)
        self.assertNotIn("--allow-physical", " ".join(self.listed(FakeAdb(rows=((EMULATOR, "device"),)))["notes"]))

    def test_a_list_that_cannot_be_read_is_an_error(self):
        for text in ("", "error: something\n"):
            with self.subTest(text), self.assertRaisesRegex(ValueError, "一覧を読めませんでした"):
                self.listed(FakeAdb(devices_text=text))

    def test_listing_only_asks_adb_for_its_version_and_the_device_list(self):
        fake = FakeAdb()
        self.listed(fake)
        self.assertEqual([["version"], ["devices", "-l"]], fake.args())

    def test_without_a_server_nothing_is_started_and_no_device_is_asked(self):
        fake = FakeAdb()
        with patch("android_capture.find_adb", return_value=Path(ADB)), patch("android_capture.subprocess.run", fake), \
                patch("android_capture.socket.create_connection", side_effect=ConnectionRefusedError()), self.assertRaisesRegex(ValueError, "start-server"):
            android_capture.list_devices()
        self.assertNotIn(["devices", "-l"], fake.args())


class OutTests(Folders):
    def test_an_output_folder_inside_the_workspace_the_playbook_or_a_pack_is_refused_before_adb_is_called(self):
        for out, word in ((self.workspace / "shots", "外のフォルダ"), (self.playbook / "shots", "外のフォルダ"),
                          (self.root / "07_submission", "素材パック"), (self.root / "x" / "02_images" / "a", "素材パック")):
            fake = FakeAdb()
            with self.subTest(out), self.assertRaisesRegex(ValueError, word):
                self.run_shot(fake, out=out)
            self.assertEqual([], fake.calls)

    def test_a_link_a_file_and_a_missing_parent_are_refused(self):
        real = self.root / "real"
        real.mkdir()
        link = self.root / "link"
        link.symlink_to(real)
        file = self.root / "file"
        file.write_text("x")
        for out, word in ((link, "リンク"), (file, "フォルダにしてください"), (self.root / "no" / "shots", "親フォルダ")):
            with self.subTest(out), self.assertRaisesRegex(ValueError, word):
                self.run_shot(FakeAdb(), out=out)


class ShotTests(Folders):
    def test_one_shot_asks_adb_exactly_these_questions_and_each_call_to_the_device_names_it(self):
        fake = FakeAdb()
        result = self.run_shot(fake, app=APP)
        self.assertEqual([["version"], ["devices", "-l"], ["-s", EMULATOR, "shell", "getprop", "ro.kernel.qemu"],
                ["-s", EMULATOR, "shell", "getprop", "sys.boot_completed"],
                          ["-s", EMULATOR, "shell", "getprop", "ro.build.version.sdk"], ["-s", EMULATOR, "shell", "pidof", APP],
                          ["-s", EMULATOR, "exec-out", "screencap", "-p"]], fake.args())
        for argv, kwargs in fake.calls:
            self.assertEqual([ADB, "-H", "127.0.0.1", "-P", "5037"], argv[:5])
            self.assertIs(False, kwargs["shell"])
            self.assertIn("timeout", kwargs)
        data = (self.out / "01.png").read_bytes()
        self.assertEqual(real_png(*ROOMY), data)
        self.assertEqual({"name": "01.png", "path": str(self.out.resolve() / "01.png"), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                          "width": 1080, "height": 2400, "color_type": 2, "alpha": False,
                          "content_check": {"state": "varied", "threshold": device_capture.NEARLY_ONE_COLOR}}, result["file"])
        self.assertEqual((EMULATOR, "emulator", 35), (result["device"]["serial"], result["device"]["kind"], result["device"]["api_level"]))
        self.assertEqual(APP, result["app"])
        self.assertEqual(["01.png"], sorted(path.name for path in self.out.iterdir()))

    def test_without_an_app_the_result_says_the_app_was_not_checked_and_pidof_is_not_called(self):
        fake = FakeAdb()
        result = self.run_shot(fake)
        self.assertTrue(any("起動しているかは確認していません" in note for note in result["notes"]))
        self.assertNotIn("pidof", json.dumps(fake.args()))

    def test_the_notes_say_nothing_on_the_device_was_changed_and_that_the_pack_was_not_touched(self):
        notes = " ".join(self.run_shot(FakeAdb())["notes"])
        self.assertIn("変えていません", notes)
        self.assertIn("素材パックには入れていません", notes)

    def test_the_next_shot_takes_the_next_number_and_nothing_is_replaced(self):
        self.out.mkdir()
        (self.out / "01.png").write_bytes(b"mine")
        (self.out / "03.png").write_bytes(b"also mine")
        self.assertEqual("02.png", self.run_shot(FakeAdb())["file"]["name"])
        self.assertEqual("04.png", self.run_shot(FakeAdb())["file"]["name"])
        self.assertEqual(b"mine", (self.out / "01.png").read_bytes())
        self.assertEqual(b"also mine", (self.out / "03.png").read_bytes())

    def test_a_folder_with_99_pictures_is_refused_and_nothing_is_added(self):
        self.out.mkdir()
        for number in range(1, 100):
            (self.out / f"{number:02d}.png").write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "99枚"):
            self.run_shot(FakeAdb())
        self.assertEqual(99, len(list(self.out.iterdir())))

    def test_a_number_taken_in_the_meantime_is_never_overwritten(self):
        self.out.mkdir()
        fake = FakeAdb()
        with patch("android_capture.next_name", return_value="01.png"):
            (self.out / "01.png").write_bytes(b"mine")
            with self.assertRaisesRegex(ValueError, "上書きせずに中止"):
                self.run_shot(fake)
        self.assertEqual(b"mine", (self.out / "01.png").read_bytes())
        self.assertEqual(["01.png"], sorted(path.name for path in self.out.iterdir()))

    def test_a_failed_shot_leaves_no_part_file_and_removes_a_folder_it_made(self):
        for fake, word in ((FakeAdb(screencap_code=1, screencap_error="error: closed"), "撮れませんでした.*error: closed"),
                           (FakeAdb(picture=None), "撮れませんでした"), (FakeAdb(picture=b""), "撮れませんでした"),
                           (FakeAdb(picture=b"not a picture"), "PNGとして読めません"),
                           (FakeAdb(picture=png(10, 10)[:-5]), "PNGとして読めません"),
                           (FakeAdb(picture=b"error: no displays\n"), "PNGとして読めません")):
            with self.subTest(word), self.assertRaisesRegex(ValueError, word):
                self.run_shot(fake)
            self.assertFalse(self.out.exists())
        self.out.mkdir()
        with self.assertRaises(ValueError):
            self.run_shot(FakeAdb(picture=b"junk"))
        self.assertEqual([], list(self.out.iterdir()))

    def test_a_picture_over_the_limit_is_refused(self):
        with patch("android_capture.FILE_LIMIT", 10), self.assertRaisesRegex(ValueError, "大きすぎます"):
            self.run_shot(FakeAdb())
        self.assertFalse(self.out.exists())

    def test_a_link_planted_at_the_part_file_name_is_never_followed_into_another_file(self):
        self.out.mkdir()
        victim = self.root / "victim.txt"
        victim.write_text("keep me")
        part = self.out / f".shot-{hashlib.sha256(EMULATOR.encode()).hexdigest()[:8]}.part"
        part.symlink_to(victim)
        fake = FakeAdb()
        with patch("pathlib.Path.unlink"), self.assertRaisesRegex(ValueError, "一時ファイルを新しく作れませんでした"):
            self.run_shot(fake)
        self.assertEqual("keep me", victim.read_text())
        self.assertNotIn(["-s", EMULATOR, "exec-out", "screencap", "-p"], fake.args())

    def test_an_interrupt_leaves_no_part_file_and_no_folder(self):
        with self.assertRaises(KeyboardInterrupt):
            self.run_shot(FakeAdb(raises={"exec-out": KeyboardInterrupt()}))
        self.assertFalse(self.out.exists())

    def test_a_device_that_is_not_connected_is_refused_and_no_device_call_is_made(self):
        fake = FakeAdb()
        with self.assertRaisesRegex(ValueError, "つながっていません.*起動せず"):
            self.run_shot(fake, serial="emulator-5560")
        self.assertEqual([["version"], ["devices", "-l"]], fake.args())
        self.assertFalse(self.out.exists())

    def test_a_device_that_is_not_ready_is_refused_with_its_state(self):
        for state in ("offline", "unauthorized", "no permissions", "recovery", "bootloader"):
            fake = FakeAdb(rows=((EMULATOR, state),))
            with self.subTest(state), self.assertRaisesRegex(ValueError, f"「{state.split()[0]}"):
                self.run_shot(fake)
            self.assertNotIn(["-s", EMULATOR, "exec-out", "screencap", "-p"], fake.args())

    def test_a_phone_is_refused_without_allow_physical_and_taken_with_it(self):
        fake = FakeAdb(rows=((PHONE, "device"),))
        with self.assertRaisesRegex(ValueError, "--allow-physical"):
            self.run_shot(fake, serial=PHONE)
        self.assertEqual([["version"], ["devices", "-l"]], fake.args())
        self.assertFalse(self.out.exists())
        with_flag = self.run_shot(FakeAdb(rows=((PHONE, "device"),)), serial=PHONE, allow_physical=True)
        self.assertEqual("physical", with_flag["device"]["kind"])
        self.assertTrue(any("個人情報" in note for note in with_flag["notes"]))
        self.assertTrue((self.out / "01.png").is_file())

    def test_allow_physical_does_not_let_an_odd_serial_pass_as_an_emulator(self):
        fake = FakeAdb(rows=(("emulator-5555", "device"),))
        with self.assertRaisesRegex(ValueError, "--allow-physical"):
            self.run_shot(fake, serial="emulator-5555")

    def test_an_emulator_serial_that_the_device_does_not_back_is_taken_as_a_phone_before_anything_changes(self):
        # A forwarded port can carry a phone under an emulator-shaped serial: the device's own qemu property decides.
        quiet = {"ro.kernel.qemu": "", "ro.boot.qemu": ""}
        fake = FakeAdb(props=quiet)
        with self.assertRaisesRegex(ValueError, "--allow-physical"):
            self.run_shot(fake)
        self.assertFalse(self.out.exists())
        for options, word in ((dict(app=APP, language=["ja"], recreate=True), "言語"), (dict(clean_status_bar=True), "ステータスバー")):
            fake = FakeAdb(props=quiet)
            with self.subTest(word), self.assertRaisesRegex(ValueError, word):
                self.run_shot(fake, allow_physical=True, **options)
            self.assertFalse(any("set-app-locales" in args or "broadcast" in args or "put" in args for args in fake.args()))
        taken = self.run_shot(FakeAdb(props=quiet), allow_physical=True)
        self.assertEqual("physical", taken["device"]["kind"])
        self.assertTrue(any("個人情報" in note for note in taken["notes"]))
        newer = self.run_shot(FakeAdb(props={"ro.kernel.qemu": "", "ro.boot.qemu": "1"}))
        self.assertEqual("emulator", newer["device"]["kind"])

    def test_the_flag_changes_nothing_for_an_emulator(self):
        without = self.run_shot(FakeAdb())
        self.assertFalse(any("個人情報" in note for note in without["notes"]))
        self.assertEqual("02.png", self.run_shot(FakeAdb(), allow_physical=True)["file"]["name"])

    def test_a_device_that_has_not_finished_booting_is_refused(self):
        for value in ("", "0", "2"):
            fake = FakeAdb(props={"sys.boot_completed": value})
            with self.subTest(value), self.assertRaisesRegex(ValueError, "起動が終わっていません"):
                self.run_shot(fake)
            self.assertNotIn(["-s", EMULATOR, "exec-out", "screencap", "-p"], fake.args())

    def test_an_app_that_is_not_running_is_refused_and_not_started(self):
        for fake in (FakeAdb(pids="", pid_code=1), FakeAdb(pids="", pid_code=0)):
            with self.subTest(fake.pid_code), self.assertRaisesRegex(ValueError, "起動していません.*起動しません"):
                self.run_shot(fake, app=APP)
            self.assertNotIn(["-s", EMULATOR, "exec-out", "screencap", "-p"], fake.args())
            self.assertFalse(self.out.exists())

    def test_two_processes_count_as_running_and_a_pidof_that_does_not_exist_is_an_error_not_a_guess(self):
        self.assertEqual(APP, self.run_shot(FakeAdb(pids="123 456\n"), app=APP)["app"])
        with self.assertRaisesRegex(ValueError, "確かめられませんでした"):
            self.run_shot(FakeAdb(pids="/system/bin/sh: pidof: not found\n", pid_code=127), app=APP)

    def test_a_bad_serial_or_package_is_refused_before_anything_runs(self):
        for kwargs, word in (({"serial": "-s"}, "--device"), ({"serial": "a b"}, "--device"), ({"serial": ""}, "--device"),
                             ({"app": "app"}, "--app"), ({"app": "a;b.c"}, "--app"), ({"app": ""}, "--app")):
            fake = FakeAdb()
            with self.subTest(kwargs), self.assertRaisesRegex(ValueError, word):
                self.run_shot(fake, **kwargs)
            self.assertEqual([], fake.calls)

    def test_a_server_that_is_not_running_or_of_another_version_stops_the_shot_before_any_device_call(self):
        fake = FakeAdb()
        with patch("android_capture.find_adb", return_value=Path(ADB)), patch("android_capture.subprocess.run", fake), \
                patch("android_capture.socket.create_connection", side_effect=ConnectionRefusedError()), self.assertRaisesRegex(ValueError, "start-server"):
            android_capture.shot(EMULATOR, self.out, None, self.workspace, self.playbook)
        self.assertEqual([["version"]], fake.args())
        fake = FakeAdb()
        with self.assertRaisesRegex(ValueError, "版が違います"):
            self.run_shot(fake, server=40)
        self.assertEqual([["version"]], fake.args())
        self.assertFalse(self.out.exists())

    def test_the_size_is_judged_against_google_plays_ranges_and_the_picture_is_never_changed(self):
        result = self.run_shot(FakeAdb(picture=real_png(1080, 2400)))
        self.assertEqual("listed", result["size"]["state"])
        self.assertEqual(["phone", "tablet"], [slot["kind"] for slot in result["size"]["slots"]])
        self.assertTrue(result["size"]["form"]["ok"])
        wide = self.run_shot(FakeAdb(picture=real_png(300, 700)))
        self.assertEqual("not_listed", wide["size"]["state"])
        self.assertEqual(real_png(300, 700), (self.out / "02.png").read_bytes())

    def test_a_picture_with_alpha_is_taken_unchanged_and_the_notes_say_google_play_does_not_take_it(self):
        result = self.run_shot(FakeAdb(picture=real_png(1080, 2400, color=6)))
        self.assertTrue(result["file"]["alpha"])
        self.assertFalse(result["size"]["form"]["ok"])
        self.assertTrue(any("アルファ" in note and "変換しません" in note for note in result["notes"]))
        self.assertEqual(real_png(1080, 2400, color=6), (self.out / "01.png").read_bytes())

    def test_the_result_holds_no_picture_and_no_file_content(self):
        text = json.dumps(self.run_shot(FakeAdb(), app=APP), ensure_ascii=False)
        self.assertNotIn("IHDR", text)
        self.assertLess(len(text), 5000)


def answer(text, code=0):
    """A stand-in for subprocess.run that always gives the same answer."""
    def run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, code, text.encode(), b"")
    return run


class LanguageOptionTests(unittest.TestCase):
    def check(self, language=("ja",), recreate=True, wait=None, app=APP):
        return android_capture.check_language_options(None if language is None else list(language), recreate, wait, app)

    def test_no_language_gives_no_plan_and_the_other_options_need_one(self):
        self.assertIsNone(self.check(None, recreate=False))
        self.assertIsNone(android_capture.check_language_options([], False, None, None))
        for kwargs in ({"recreate": True}, {"wait": 3}, {"wait": 0}):
            with self.subTest(kwargs), self.assertRaisesRegex(ValueError, "--language と一緒"):
                self.check(None, **{"recreate": False, **kwargs})

    def test_a_language_needs_the_app_and_the_recreate_flag(self):
        for kwargs in ({"app": None}, {"recreate": False}, {"app": None, "recreate": False}):
            with self.subTest(kwargs), self.assertRaisesRegex(ValueError, "--app.*--recreate"):
                self.check(**kwargs)

    def languages(self, *language, **kwargs):
        return [item["language"] for item in self.check(language, **kwargs)["items"]]

    def test_a_language_is_taken_in_its_canonical_spelling(self):
        self.assertEqual({"app": APP, "items": [{"language": "ja-JP"}], "wait": android_capture.WAIT_DEFAULT}, self.check(("ja-jp",)))
        self.assertEqual(["zh-Hans"], self.languages("zh-hans"))
        self.assertEqual([{"language": "ja"}], android_capture.check_language_options("ja", True, None, APP)["items"])

    def test_several_languages_are_taken_in_the_order_given_each_in_its_canonical_spelling(self):
        self.assertEqual(["ja", "en-GB", "zh-Hans", "fr"], self.languages("ja", "en-gb", "zh-hans", "fr"))
        self.assertEqual(["fr", "ja"], self.languages("fr", "ja"))
        self.assertEqual(7, self.check(("ja", "en"), wait=7)["wait"])

    def test_ten_languages_are_the_most_and_a_repeat_is_refused_in_any_case(self):
        ten = ["ja", "en", "fr", "de", "es", "it", "ko", "pt", "ru", "zh-Hans"]
        self.assertEqual(10, android_capture.LANGUAGES_MAX)
        self.assertEqual(ten, self.languages(*ten))
        with self.assertRaisesRegex(ValueError, "1回に10個まで"):
            self.check(ten + ["nl"])
        for pair in (("ja", "ja"), ("ja-JP", "ja-jp"), ("en", "fr", "EN")):
            with self.subTest(pair), self.assertRaisesRegex(ValueError, "重複"):
                self.check(pair)

    def test_a_region_pair_and_a_tag_that_is_not_a_language_are_refused(self):
        with self.assertRaisesRegex(ValueError, "言語=地域.*en-GB"):
            self.check(("en=en_GB",))
        with self.assertRaisesRegex(ValueError, "言語=地域.*en-GB"):
            self.check(("ja", "en=en_GB"))
        with self.assertRaisesRegex(ValueError, "言語の形"):
            self.check(("ja", "ja_JP"))
        for bad in ("", "j", "ja_JP", "japanese", "ja-JP-x", "ja jp", "ja;id", "-ja", "ja-", "123", "ja,en", None, 5):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, "言語の形"):
                self.check((bad,))

    def test_the_wait_is_a_whole_number_of_seconds_from_0_to_120(self):
        self.assertEqual(5, android_capture.WAIT_DEFAULT)
        for wait in (0, 1, 120):
            self.assertEqual(wait, self.check(wait=wait)["wait"])
        for wait in (-1, 121, "3", True, 2.5, [3]):
            with self.subTest(wait), self.assertRaisesRegex(ValueError, "--wait は"):
                self.check(wait=wait)

    def test_the_simulator_options_are_refused_and_the_hints_name_what_to_use(self):
        self.assertIsNone(android_capture.refuse_ios_options(False, None))
        with self.assertRaisesRegex(ValueError, "--language（10個まで）・--recreate・--wait・--clean-status-bar・--drop-alpha です"):
            android_capture.refuse_ios_options(True, None)
        for kwargs, word in (({"relaunch": True}, "--relaunch"), ({"locale": "ja_JP"}, "--locale"),
                             ({"require_system_language": True}, "--require-system-language")):
            options = {"relaunch": False, "locale": None, **kwargs}
            with self.subTest(kwargs), self.assertRaisesRegex(ValueError, word + ".*Androidでは使えません"):
                android_capture.refuse_ios_options(**options)
        with self.assertRaisesRegex(ValueError, "--recreate を使います"):
            android_capture.refuse_ios_options(True, None)
        with self.assertRaisesRegex(ValueError, "en-GB のように"):
            android_capture.refuse_ios_options(False, "ja_JP")


class LocaleCallTests(unittest.TestCase):
    def read(self, run):
        with patch("android_capture.subprocess.run", run):
            return android_capture.read_app_locales(Path(ADB), EMULATOR, APP)

    def test_the_languages_of_the_app_are_read_as_a_list(self):
        for text, tags in (("[]", []), ("[ja]", ["ja"]), ("[en-GB,ja]", ["en-GB", "ja"]), ("[zh-Hans-CN]", ["zh-Hans-CN"]),
                           ("[ja-JP-u-fw-mon,en]", ["ja-JP-u-fw-mon", "en"]), ("[" + ",".join(["ja"] * 20) + "]", ["ja"] * 20)):
            with self.subTest(text):
                self.assertEqual(tags, self.read(answer(f"Locales for {APP} for user 0 are {text}\n")))

    def test_the_call_asks_for_that_app_only(self):
        fake = FakeAdb()
        self.read(fake)
        self.assertEqual([["-s", EMULATOR, "shell", "cmd", "locale", "get-app-locales", APP]], fake.args())

    def test_a_package_the_device_does_not_have_is_an_error_though_adb_exits_with_0(self):
        for text in (f"Unknown package {APP} for userId 0\n", "Unknown package com.example.other for userId 0"):
            with self.subTest(text), self.assertRaisesRegex(ValueError, "インストールされていません"):
                self.read(answer(text, 0))
        with patch("android_capture.subprocess.run", FakeAdb()), self.assertRaisesRegex(ValueError, "インストールされていません"):
            android_capture.read_app_locales(Path(ADB), EMULATOR, "com.example.nothere")

    def test_an_answer_that_is_not_the_expected_form_is_an_error_and_never_a_guess(self):
        for text, code in (("", 0), ("error: closed", 1), (f"Locales for {APP} for user 0 are [ja]", 1), ("Locales for com.example.other for user 0 are [ja]", 0),
                           (f"Locales for {APP} for user 0 are ja", 0), (f"Locales for {APP} for user 0 are [ja;id]", 0),
                           (f"Locales for {APP} for user 0 are [ja] extra", 0), (f"Locales for {APP} for user 0 are [[ja]]", 0),
                           (f"Locales for {APP} for user 0 are [ja,,en]", 0), (f"Locales for {APP} for user 0 are [" + ",".join(["ja"] * 21) + "]", 0),
                           (f"Locales for {APP} for user x are [ja]", 0), (f"locales for {APP} for user 0 are [ja]", 0),
                           (f"Locales for {APP} for user 0 are [$(id)]", 0)):
            with self.subTest(text=text, code=code), self.assertRaisesRegex(ValueError, "読めませんでした"):
                self.read(answer(text, code))

    def write(self, run, tags):
        with patch("android_capture.subprocess.run", run):
            android_capture.write_app_locales(Path(ADB), EMULATOR, APP, tags)

    def test_setting_names_the_languages_and_clearing_names_none(self):
        fake = FakeAdb()
        self.write(fake, ["en-GB", "ja"])
        self.write(fake, [])
        self.assertEqual([["-s", EMULATOR, "shell", "cmd", "locale", "set-app-locales", APP, "--locales", "en-GB,ja"],
                          ["-s", EMULATOR, "shell", "cmd", "locale", "set-app-locales", APP]], fake.args())

    def test_a_set_that_fails_or_names_an_unknown_package_is_an_error(self):
        for run in (answer("", 1), answer(f"Unknown package {APP} for userId 0\n", 0)):
            with self.assertRaisesRegex(ValueError, "設定できませんでした"):
                self.write(run, ["ja"])

    def test_a_tag_that_is_not_of_the_allowed_shape_never_reaches_adb(self):
        fake = FakeAdb()
        for tags in (["ja;reboot"], ["$(id)"], ["ja", ""], ["-ja"], ["ja"] * 21):
            with self.subTest(tags), self.assertRaisesRegex(ValueError, "許可された形"):
                self.write(fake, tags)
        self.assertEqual([], fake.calls)

    def test_locales_are_compared_without_regard_to_case_and_shown_in_words(self):
        self.assertTrue(android_capture.same_locales(["JA", "en-gb"], ["ja", "en-GB"]))
        self.assertFalse(android_capture.same_locales(["ja"], ["ja", "en"]))
        self.assertFalse(android_capture.same_locales([], ["ja"]))
        self.assertEqual("なし（端末の言語に従う）", android_capture.show_locales([]))
        self.assertEqual("en-GB、ja", android_capture.show_locales(["en-GB", "ja"]))

    def test_the_command_that_puts_the_languages_back_is_quoted_for_a_shell_only_where_it_must_be(self):
        self.assertEqual(f"/sdk/platform-tools/adb -s {EMULATOR} shell cmd locale set-app-locales {APP}",
                         android_capture.restore_command(Path("/sdk/platform-tools/adb"), EMULATOR, APP, []))
        self.assertEqual(f"/sdk/platform-tools/adb -s {EMULATOR} shell cmd locale set-app-locales {APP} --locales en-GB,ja",
                         android_capture.restore_command(Path("/sdk/platform-tools/adb"), EMULATOR, APP, ["en-GB", "ja"]))
        self.assertTrue(android_capture.restore_command(Path("/my sdk/adb"), EMULATOR, APP, []).startswith("'/my sdk/adb' -s "))
        self.assertTrue(android_capture.restore_command(Path("/a'b/adb"), EMULATOR, APP, []).startswith("'/a'\\''b/adb' -s "))


class LanguageRun(Folders):
    """What a language shot, of one language or several, needs: the way to run it, and a check that it leaves no handler behind."""
    S = ["-s", EMULATOR, "shell", "cmd", "locale"]

    def tearDown(self):
        # Whatever the shot did, the handlers it set are gone: a leftover one would turn a later terminate signal into an exit.
        for number in (signal.SIGTERM, signal.SIGHUP):
            self.assertIsNot(android_capture.terminate, signal.getsignal(number))

    def go(self, fake=None, **kwargs):
        fake = fake or FakeAdb()
        self.fake, self.err = fake, io.StringIO()
        options = dict(app=APP, language=["ja"], recreate=True)
        with patch("android_capture.time.sleep") as self.sleep, patch("sys.stderr", self.err):
            return self.run_shot(fake, **{**options, **kwargs})

    def calls(self, *tail):
        return [["version"], ["devices", "-l"], ["-s", EMULATOR, "shell", "getprop", "ro.kernel.qemu"],
                ["-s", EMULATOR, "shell", "getprop", "sys.boot_completed"],
                ["-s", EMULATOR, "shell", "getprop", "ro.build.version.sdk"], ["-s", EMULATOR, "shell", "pidof", APP], *tail]


class LanguageShotTests(LanguageRun):
    """A shot in the app's own language: the language is set, read back, waited on, shot and put back."""

    def test_the_calls_come_in_this_order_and_the_picture_is_taken_in_the_language(self):
        result = self.go()
        self.assertEqual(self.calls([*self.S, "get-app-locales", APP], [*self.S, "set-app-locales", APP, "--locales", "ja"],
                                    [*self.S, "get-app-locales", APP], ["-s", EMULATOR, "shell", "pidof", APP],
                                    ["-s", EMULATOR, "exec-out", "screencap", "-p"], [*self.S, "set-app-locales", APP],
                                    [*self.S, "get-app-locales", APP]), self.fake.args())
        self.assertEqual([["ja"]], self.fake.shot_with)
        self.assertEqual([], self.fake.locales[APP])
        self.sleep.assert_called_once_with(5)
        self.assertEqual("01.png", result["file"]["name"])
        self.assertEqual({"requested": "ja", "applied": ["ja"], **UNCHECKED_ITEM, "original": [], "wait_seconds": 5, "restored": True, **NOT_CHECKED},
                         result["language"])
        json.dumps(result)

    def test_what_the_app_had_before_is_put_back_exactly(self):
        for original in (["en-GB", "ja"], ["ja"], ["fr-CA"]):
            with self.subTest(original):
                result = self.go(FakeAdb(locales={APP: list(original)}), out=self.root / ("o-" + "-".join(original)))
                self.assertEqual(original, self.fake.locales[APP])
                self.assertEqual((APP, original), self.fake.sets[-1])
                self.assertEqual(original, result["language"]["original"])
                self.assertEqual([["ja"]], self.fake.shot_with)

    def test_the_wait_is_the_one_asked_for(self):
        self.go(wait=0)
        self.sleep.assert_called_once_with(0)
        self.go(wait=7, out=self.root / "seven")
        self.sleep.assert_called_once_with(7)
        self.assertEqual(7, self.go(wait=7, out=self.root / "again")["language"]["wait_seconds"])

    def test_the_notes_say_what_was_changed_put_back_and_not_checked(self):
        notes = " ".join(self.go()["notes"])
        for word in ("「ja」にしてから撮りました", "アプリは再起動していません", "画面（Activity）が作り直されます", "元の値（なし（端末の言語に従う））に戻して、読み戻して確かめました",
                     "アプリが持つ言語は確認できませんでした（SDKのbuild-toolsにaapt2が見つかりません", "端末全体の言語は変えていません", "素材パックには入れていません"):
            self.assertIn(word, notes)
        self.assertNotIn("端末の設定や表示は変えていません", notes)
        self.assertNotIn("元に戻せませんでした", notes)

    def test_a_language_the_app_already_had_is_said_so(self):
        notes = " ".join(self.go(FakeAdb(locales={APP: ["ja"]}))["notes"])
        self.assertIn("撮る前からその言語に設定されていました", notes)
        self.assertNotIn("撮る前からその言語", " ".join(self.go(out=self.root / "other")["notes"]))

    def test_the_way_back_is_printed_before_anything_is_changed(self):
        seen = []
        fake = FakeAdb(locales={APP: ["en-GB", "ja"]}, set_code=lambda number, tags: seen.append(self.err.getvalue()) or 0)
        self.go(fake)
        command = f"{ADB} -s {EMULATOR} shell cmd locale set-app-locales {APP} --locales en-GB,ja"
        self.assertEqual(1, self.err.getvalue().count("[device-capture]"))
        self.assertIn(command, seen[0])
        for word in (APP, "変える前の値: en-GB、ja", "強制終了"):
            self.assertIn(word, seen[0])
        self.assertEqual(self.err.getvalue(), seen[0])

    def test_a_picture_without_a_language_prints_nothing_and_never_calls_cmd_locale(self):
        err = io.StringIO()
        fake = FakeAdb()
        with patch("sys.stderr", err):
            result = self.run_shot(fake, app=APP)
        self.assertEqual("", err.getvalue())
        self.assertNotIn("locale", json.dumps(fake.args()))
        self.assertNotIn("language", result)

    def refused(self, fake, word, **kwargs):
        with self.assertRaisesRegex(ValueError, word):
            self.go(fake, **kwargs)
        self.assertEqual([], fake.sets)
        self.assertNotIn(["-s", EMULATOR, "exec-out", "screencap", "-p"], fake.args())
        self.assertFalse(self.out.exists())
        self.sleep.assert_not_called()
        self.assertEqual("", self.err.getvalue())

    def test_a_phone_is_never_changed_even_with_allow_physical(self):
        for allow in (False, True):
            with self.subTest(allow):
                self.refused(FakeAdb(rows=((PHONE, "device"),)), "エミュレータだけ", serial=PHONE, allow_physical=allow)
        self.refused(FakeAdb(rows=(("emulator-5555", "device"),)), "エミュレータだけ", serial="emulator-5555", allow_physical=True)

    def test_a_device_older_than_android_13_or_of_unknown_version_is_never_changed(self):
        for level in ("32", "30", "0", "", "x", "33.0"):
            with self.subTest(level):
                self.refused(FakeAdb(props={"ro.build.version.sdk": level}), "Android 13", out=self.root / f"api-{level or 'none'}")
        self.assertEqual("ja", self.go(FakeAdb(props={"ro.build.version.sdk": "33"}), out=self.root / "api33")["language"]["applied"][0])
        self.assertEqual("ja", self.go(FakeAdb(props={"ro.build.version.sdk": "34"}), out=self.root / "api34")["language"]["applied"][0])

    def test_an_app_the_device_does_not_have_or_that_is_not_running_is_never_changed(self):
        self.refused(FakeAdb(get_text=f"Unknown package {APP} for userId 0\n"), "インストールされていません")
        self.refused(FakeAdb(pids="", pid_code=1), "起動していません")
        self.refused(FakeAdb(pids="", pid_code=0), "起動していません")

    def test_a_language_setting_that_cannot_be_read_is_never_changed(self):
        self.refused(FakeAdb(get_text="Locales: ja"), "読めませんでした")
        self.refused(FakeAdb(get_text=f"Locales for {APP} for user 0 are [ja;reboot]"), "読めませんでした")

    def test_bad_options_are_refused_before_adb_is_called(self):
        for kwargs, word in (({"app": None}, "--app"), ({"recreate": False}, "--recreate"), ({"language": ["ja", "JA"]}, "重複"),
                             ({"language": ["ja", "en=en_GB"]}, "言語=地域"), ({"language": ["en=en_GB"]}, "言語=地域"),
                             ({"language": ["ja", "en", "fr", "de", "es", "it", "ko", "pt", "ru", "zh", "nl"]}, "10個まで"), ({"language": ["ja_JP"]}, "言語の形"), ({"wait": 121}, "--wait")):
            fake = FakeAdb()
            with self.subTest(kwargs), self.assertRaisesRegex(ValueError, word):
                self.go(fake, **kwargs)
            self.assertEqual([], fake.calls)
            self.assertFalse(self.out.exists())

    def failed(self, fake, word, original=(), **kwargs):
        with self.assertRaisesRegex(ValueError, word) as caught:
            self.go(fake, **kwargs)
        self.assertEqual(list(original), self.fake.locales[APP])
        self.assertEqual((APP, list(original)), self.fake.sets[-1])
        self.assertFalse(self.out.exists())
        return str(caught.exception)

    def test_a_picture_that_cannot_be_taken_still_puts_the_language_back(self):
        fake = FakeAdb(locales={APP: ["en-GB"]}, screencap_code=1)
        self.failed(fake, "画面を撮れませんでした", original=["en-GB"])
        self.assertEqual([(APP, ["ja"]), (APP, ["en-GB"])], fake.sets)
        self.assertEqual(self.calls([*self.S, "get-app-locales", APP], [*self.S, "set-app-locales", APP, "--locales", "ja"],
                                    [*self.S, "get-app-locales", APP], ["-s", EMULATOR, "shell", "pidof", APP],
                                    ["-s", EMULATOR, "exec-out", "screencap", "-p"], [*self.S, "set-app-locales", APP, "--locales", "en-GB"],
                                    [*self.S, "get-app-locales", APP]), fake.args())

    def test_a_device_that_keeps_the_old_language_is_caught_by_reading_it_back(self):
        fake = FakeAdb(ignore_set=lambda number: number == 0)
        text = self.failed(fake, "読み戻すと「なし（端末の言語に従う）」でした")
        self.assertIn("撮らずに中止しました", text)
        self.assertEqual([], fake.shot_with)
        self.sleep.assert_not_called()

    def test_a_set_that_fails_is_followed_by_a_put_back_all_the_same(self):
        fake = FakeAdb(set_code=lambda number, tags: 1 if number == 0 else 0)
        self.failed(fake, "設定できませんでした")
        self.assertEqual(2, len(fake.sets))
        self.assertEqual([], fake.shot_with)

    def test_a_readback_in_another_case_is_the_same_language(self):
        result = self.go(FakeAdb(readback=lambda package, tags: [item.upper() for item in tags]))
        self.assertEqual(["JA"], result["language"]["applied"])
        self.assertTrue(result["language"]["restored"])

    def test_an_app_that_stops_after_the_change_is_reported_and_the_language_put_back(self):
        fake = FakeAdb(pids_after_set="", pid_code_after_set=1)
        text = self.failed(fake, "落ちた可能性")
        self.assertEqual([], fake.shot_with)
        fake = FakeAdb(pids_after_set="/system/bin/sh: pidof: not found\n", pid_code_after_set=127)
        self.failed(fake, "確かめられませんでした", out=self.root / "second")

    def test_an_interrupt_during_the_shot_puts_the_language_back_and_leaves_nothing(self):
        def interrupt():
            raise KeyboardInterrupt()
        fake = FakeAdb(locales={APP: ["fr"]}, on_screencap=interrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.go(fake)
        self.assertEqual(["fr"], fake.locales[APP])
        self.assertFalse(self.out.exists())

    def test_a_terminate_or_hang_up_signal_puts_the_language_back_and_the_handlers_are_given_back(self):
        for number in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(number):
                before = {name: signal.getsignal(name) for name in (signal.SIGTERM, signal.SIGHUP)}
                fake = FakeAdb(locales={APP: ["fr"]}, on_screencap=lambda number=number: os.kill(os.getpid(), number))
                with self.assertRaises(SystemExit) as caught:
                    self.go(fake, out=self.root / f"signal-{int(number)}")
                self.assertEqual(128 + int(number), caught.exception.code)
                self.assertEqual(["fr"], fake.locales[APP])
                self.assertEqual(before, {name: signal.getsignal(name) for name in before})

    def test_the_handlers_are_given_back_after_a_good_shot_and_after_a_refusal(self):
        before = {name: signal.getsignal(name) for name in (signal.SIGTERM, signal.SIGHUP)}
        self.go()
        self.assertEqual(before, {name: signal.getsignal(name) for name in before})
        with self.assertRaises(ValueError):
            self.go(FakeAdb(screencap_code=1), out=self.root / "late")
        self.assertEqual(before, {name: signal.getsignal(name) for name in before})

    def test_a_language_that_cannot_be_put_back_is_said_with_the_command_after_a_good_shot(self):
        fake = FakeAdb(locales={APP: ["en-GB"]}, set_code=lambda number, tags: 1 if number == 1 else 0)
        result = self.go(fake)
        command = f"{ADB} -s {EMULATOR} shell cmd locale set-app-locales {APP} --locales en-GB"
        self.assertTrue((self.out / "01.png").is_file())
        self.assertFalse(result["language"]["restored"])
        self.assertEqual(command, result["language"]["restore_command"])
        notes = " ".join(result["notes"])
        self.assertIn("元に戻せませんでした。次を実行して戻してください: " + command, notes)
        self.assertNotIn("読み戻して確かめました", notes)

    def test_a_put_back_that_reads_back_wrong_or_times_out_counts_as_not_put_back(self):
        for fake in (FakeAdb(ignore_set=lambda number: number == 1),
                     FakeAdb(set_code=lambda number, tags: (_ for _ in ()).throw(subprocess.TimeoutExpired("adb", 15)) if number == 1 else 0)):
            with self.subTest(fake.ignore_set):
                result = self.go(fake, out=self.root / f"put-{id(fake)}")
                self.assertFalse(result["language"]["restored"])
                self.assertIn("set-app-locales", result["language"]["restore_command"])

    def test_a_failed_shot_and_a_failed_put_back_are_in_one_message(self):
        fake = FakeAdb(locales={APP: ["en-GB"]}, screencap_code=1, set_code=lambda number, tags: 1 if number == 1 else 0)
        with self.assertRaisesRegex(ValueError, "画面を撮れませんでした.*さらに、アプリの言語を元に戻せませんでした。次を実行して戻してください: .*set-app-locales " + re.escape(APP) + " --locales en-GB"):
            self.go(fake)
        self.assertFalse(self.out.exists())

    def test_the_picture_is_kept_and_never_changed_and_its_number_is_the_next_free_one(self):
        self.out.mkdir()
        (self.out / "01.png").write_bytes(b"mine")
        result = self.go()
        self.assertEqual("02.png", result["file"]["name"])
        self.assertEqual(real_png(*ROOMY), (self.out / "02.png").read_bytes())
        self.assertEqual(b"mine", (self.out / "01.png").read_bytes())
        self.assertEqual(["01.png", "02.png"], sorted(path.name for path in self.out.iterdir()))


class LanguagesShotTests(LanguageRun):
    """One shot per language in one run: each language is set, read back, waited on and shot in turn, each picture goes into a
    folder of its own, and the languages the app had are put back once, at the end."""
    INDEX = {"ja": 1, "en": 2, "fr": 3, "de": 4}

    def make(self, **kwargs):
        """An emulator whose pictures differ from language to language, as the text of a real screen does."""
        return FakeAdb(picture_for=lambda tags: distinct_png(self.INDEX.get(tags[0], 0) if tags else 0), **kwargs)

    def many(self, fake=None, languages=("ja", "en"), **kwargs):
        return self.go(fake or self.make(), language=list(languages), **kwargs)

    def shown(self, *parts):
        """A path under the output folder as the command writes it: with the folder's links (/var on a Mac) resolved."""
        return str(self.out.resolve().joinpath(*parts))

    def test_the_calls_come_in_this_order_one_picture_a_language_and_the_old_value_is_put_back_once(self):
        result = self.many()
        one = lambda tag: [[*self.S, "set-app-locales", APP, "--locales", tag], [*self.S, "get-app-locales", APP],
                           ["-s", EMULATOR, "shell", "pidof", APP], ["-s", EMULATOR, "exec-out", "screencap", "-p"]]
        self.assertEqual(self.calls([*self.S, "get-app-locales", APP], *one("ja"), *one("en"),
                                    [*self.S, "set-app-locales", APP], [*self.S, "get-app-locales", APP]), self.fake.args())
        self.assertEqual([["ja"], ["en"]], self.fake.shot_with)
        self.assertEqual([(APP, ["ja"]), (APP, ["en"]), (APP, [])], self.fake.sets)
        self.assertEqual([], self.fake.locales[APP])
        self.assertEqual(["ja", "en"], [file["language"] for file in result["files"]])
        self.assertEqual(["01.png", "01.png"], [file["name"] for file in result["files"]])
        self.assertNotIn("file", result)
        self.assertNotIn("language", result)
        self.assertEqual({"items": [{"requested": "ja", "applied": ["ja"], **UNCHECKED_ITEM}, {"requested": "en", "applied": ["en"], **UNCHECKED_ITEM}],
                          "original": [], "wait_seconds": 5, "restored": True, **NOT_CHECKED}, result["languages"])
        json.dumps(result)

    def test_what_the_app_had_before_is_put_back_exactly_and_only_once(self):
        for original in (["en-GB", "ja"], ["fr-CA"], []):
            with self.subTest(original):
                fake = self.make(locales={APP: list(original)})
                result = self.many(fake, languages=("ja", "en", "fr"), out=self.root / ("o-" + "-".join(original)))
                self.assertEqual(original, fake.locales[APP])
                self.assertEqual([(APP, ["ja"]), (APP, ["en"]), (APP, ["fr"]), (APP, original)], fake.sets)
                self.assertEqual(original, result["languages"]["original"])
                self.assertEqual([["ja"], ["en"], ["fr"]], fake.shot_with)

    def test_each_language_has_a_folder_of_its_own_in_its_canonical_spelling_and_nothing_lies_beside_them(self):
        result = self.many(languages=("ja", "zh-hans"))
        self.assertEqual(["ja", "zh-Hans"], sorted(path.name for path in self.out.iterdir()))
        self.assertTrue(all(path.is_dir() for path in self.out.iterdir()))
        self.assertEqual(distinct_png(1), (self.out / "ja" / "01.png").read_bytes())
        self.assertEqual(distinct_png(0), (self.out / "zh-Hans" / "01.png").read_bytes())
        self.assertEqual([self.shown("ja", "01.png"), self.shown("zh-Hans", "01.png")], [file["path"] for file in result["files"]])
        self.assertEqual([], [path for path in self.out.rglob("*") if path.name.startswith(".")])

    def test_a_picture_that_is_already_in_a_language_folder_is_never_replaced(self):
        (self.out / "ja").mkdir(parents=True)
        (self.out / "ja" / "01.png").write_bytes(b"mine")
        (self.out / "readme.txt").write_bytes(b"also mine")
        result = self.many()
        self.assertEqual(["02.png", "01.png"], [file["name"] for file in result["files"]])
        self.assertEqual(b"mine", (self.out / "ja" / "01.png").read_bytes())
        self.assertEqual(b"also mine", (self.out / "readme.txt").read_bytes())
        self.assertEqual(distinct_png(1), (self.out / "ja" / "02.png").read_bytes())

    def test_one_language_still_goes_into_the_folder_itself_with_the_result_it_had(self):
        result = self.many(languages=("ja",))
        self.assertEqual("01.png", result["file"]["name"])
        self.assertEqual(self.shown("01.png"), result["file"]["path"])
        self.assertNotIn("language", result["file"])
        self.assertNotIn("files", result)
        self.assertNotIn("languages", result)
        self.assertEqual(["01.png"], [path.name for path in self.out.iterdir()])

    def test_the_wait_is_made_after_each_language(self):
        self.many(languages=("ja", "en", "fr"), wait=3)
        self.assertEqual([3, 3, 3], [call.args[0] for call in self.sleep.call_args_list])
        self.assertEqual(0, self.many(wait=0, out=self.root / "again")["languages"]["wait_seconds"])
        self.assertEqual([0, 0], [call.args[0] for call in self.sleep.call_args_list])

    def test_the_way_back_is_printed_once_before_anything_is_changed(self):
        seen = []
        fake = self.make(locales={APP: ["en-GB", "ja"]}, set_code=lambda number, tags: seen.append(self.err.getvalue()) or 0)
        self.many(fake)
        self.assertEqual(1, self.err.getvalue().count("[device-capture]"))
        self.assertEqual(3, len(seen))
        self.assertEqual({self.err.getvalue()}, set(seen))
        self.assertIn(f"{ADB} -s {EMULATOR} shell cmd locale set-app-locales {APP} --locales en-GB,ja", seen[0])

    def test_the_notes_say_what_was_changed_in_which_order_and_put_back_once(self):
        notes = " ".join(self.many()["notes"])
        for word in ("「ja」、「en」の順に、1つずつ設定して撮りました", "アプリは再起動していません", "設定を変えるたびに画面（Activity）が作り直されます", "言語ごとのフォルダに入れました",
                     "元の値（なし（端末の言語に従う））に1回だけ戻して、読み戻して確かめました", "アプリが持つ言語は確認できませんでした", "端末全体の言語は変えていません",
                     "素材パックには入れていません"):
            self.assertIn(word, notes)
        self.assertNotIn("元に戻せませんでした", notes)
        self.assertNotIn("撮る前からその言語", notes)

    def test_a_language_the_app_already_had_is_named_and_is_still_set_and_shot(self):
        fake = self.make(locales={APP: ["en"]})
        notes = " ".join(self.many(fake, languages=("en", "ja"))["notes"])
        self.assertIn("「en」 は、撮る前からその言語に設定されていました", notes)
        self.assertEqual([(APP, ["en"]), (APP, ["ja"]), (APP, ["en"])], fake.sets)
        self.assertEqual([["en"], ["ja"]], fake.shot_with)

    def refused(self, fake, word, **kwargs):
        with self.assertRaisesRegex(ValueError, word):
            self.many(fake, **kwargs)
        self.assertEqual([], fake.sets)
        self.assertNotIn(["-s", EMULATOR, "exec-out", "screencap", "-p"], fake.args())
        self.sleep.assert_not_called()
        self.assertEqual("", self.err.getvalue())

    def test_a_language_folder_that_is_a_link_a_file_or_full_is_refused_before_adb_is_called(self):
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        self.out.mkdir()
        (self.out / "ja").symlink_to(elsewhere)
        fake = self.make()
        self.refused(fake, "「ja」フォルダがリンクです")
        self.assertEqual([], fake.calls)
        self.assertEqual([], list(elsewhere.iterdir()))
        other = self.root / "second"
        other.mkdir()
        (other / "en").write_bytes(b"x")
        fake = self.make()
        self.refused(fake, "「en」がフォルダではありません", out=other)
        self.assertEqual([], fake.calls)
        third = self.root / "third"
        (third / "ja").mkdir(parents=True)
        for number in range(1, 100):
            (third / "ja" / f"{number:02d}.png").write_bytes(b"x")
        fake = self.make()
        self.refused(fake, "99枚", out=third)
        self.assertEqual([], fake.calls)
        self.assertEqual(99, len(list((third / "ja").iterdir())))

    def test_an_output_folder_that_cannot_be_made_is_a_message_and_changes_nothing_on_the_device(self):
        closed = self.root / "closed"
        closed.mkdir()
        closed.chmod(0o500)
        self.addCleanup(closed.chmod, 0o700)
        if os.access(closed, os.W_OK):
            self.skipTest("this account can write into a folder that has no write permission")
        fake = self.make()
        with self.assertRaisesRegex(ValueError, "出力先のフォルダを作れませんでした"):
            self.many(fake, out=closed / "shots")
        self.assertEqual([], fake.sets)
        self.assertEqual("", self.err.getvalue())
        self.assertEqual([], list(closed.iterdir()))

    def test_a_phone_and_a_device_older_than_android_13_are_never_changed_for_several_languages_either(self):
        self.refused(self.make(rows=((PHONE, "device"),)), "エミュレータだけ", serial=PHONE, allow_physical=True)
        self.refused(self.make(props={"ro.build.version.sdk": "32"}), "Android 13", out=self.root / "old")
        self.assertFalse(self.out.exists())

    def test_a_picture_that_cannot_be_taken_stops_the_run_keeps_the_earlier_pictures_and_puts_the_languages_back(self):
        fake = FakeAdb(locales={APP: ["fr"]}, picture_for=lambda tags: None if tags == ["en"] else distinct_png(1))
        with self.assertRaisesRegex(ValueError, "言語「en」の撮影で止まりました。画面を撮れませんでした。.*"
                                    "ここまでに撮れた画像は、削除せずに残してあります: " + re.escape(self.shown("ja", "01.png"))) as caught:
            self.go(fake, language=["ja", "en", "de"])
        self.assertNotIn("さらに", str(caught.exception))
        self.assertEqual(["fr"], fake.locales[APP])
        self.assertEqual([(APP, ["ja"]), (APP, ["en"]), (APP, ["fr"])], fake.sets)
        self.assertEqual(["ja"], [path.name for path in self.out.iterdir()])
        self.assertEqual(distinct_png(1), (self.out / "ja" / "01.png").read_bytes())
        self.assertEqual(1, self.err.getvalue().count("[device-capture]"))

    def test_a_run_that_stops_at_the_first_language_keeps_nothing_and_removes_the_folders_it_made(self):
        fake = FakeAdb(locales={APP: ["fr"]}, screencap_code=1)
        with self.assertRaisesRegex(ValueError, "言語「ja」の撮影で止まりました。画面を撮れませんでした") as caught:
            self.go(fake, language=["ja", "en"])
        self.assertNotIn("ここまでに撮れた画像", str(caught.exception))
        self.assertEqual(["fr"], fake.locales[APP])
        self.assertFalse(self.out.exists())
        self.out.mkdir()
        with self.assertRaisesRegex(ValueError, "撮れませんでした"):
            self.go(FakeAdb(screencap_code=1), language=["ja", "en"])
        self.assertEqual([], list(self.out.iterdir()))  # A folder that was there before is not the command's to remove.
        (self.out / "keep.txt").write_bytes(b"mine")
        with self.assertRaisesRegex(ValueError, "撮れませんでした"):
            self.go(FakeAdb(screencap_code=1), language=["ja", "en"])
        self.assertEqual(["keep.txt"], [path.name for path in self.out.iterdir()])

    def test_a_failed_run_and_a_failed_put_back_are_in_one_message_with_the_pictures_kept(self):
        fake = FakeAdb(locales={APP: ["en-GB"]}, picture_for=lambda tags: None if tags == ["en"] else distinct_png(1),
                       set_code=lambda number, tags: 1 if number == 2 else 0)
        command = f"{ADB} -s {EMULATOR} shell cmd locale set-app-locales {APP} --locales en-GB"
        with self.assertRaisesRegex(ValueError, "言語「en」の撮影で止まりました.*ここまでに撮れた画像は、削除せずに残してあります: .*01\\.png。 "
                                    "さらに、アプリの言語を元に戻せませんでした。次を実行して戻してください: " + re.escape(command)):
            self.go(fake, language=["ja", "en"])
        self.assertTrue((self.out / "ja" / "01.png").is_file())

    def test_a_device_that_keeps_the_old_language_is_caught_for_the_second_language_too(self):
        fake = self.make(ignore_set=lambda number: number == 1)
        with self.assertRaisesRegex(ValueError, "言語「en」の撮影で止まりました。アプリの言語を「en」に設定しましたが、読み戻すと「ja」でした.*撮らずに中止しました.*ここまでに撮れた画像"):
            self.go(fake, language=["ja", "en"])
        self.assertEqual([["ja"]], fake.shot_with)
        self.assertEqual([], fake.locales[APP])
        self.assertEqual((APP, []), fake.sets[-1])

    def test_an_app_that_stops_after_a_later_language_is_reported_and_the_languages_put_back(self):
        fake = self.make(locales={APP: ["fr"]})
        fake.on_screencap = lambda: (setattr(fake, "pids", ""), setattr(fake, "pid_code", 1))
        with self.assertRaisesRegex(ValueError, "言語「en」の撮影で止まりました。言語を変えた後、アプリが起動した状態ではなくなりました"):
            self.go(fake, language=["ja", "en"])
        self.assertEqual(["fr"], fake.locales[APP])
        self.assertEqual([["ja"]], fake.shot_with)
        self.assertTrue((self.out / "ja" / "01.png").is_file())

    def test_an_interrupt_between_languages_puts_the_languages_back_and_says_what_was_kept(self):
        taken = []
        def interrupt():
            taken.append(1)
            if len(taken) == 2:
                raise KeyboardInterrupt()
        fake = self.make(locales={APP: ["fr"]}, on_screencap=interrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.go(fake, language=["ja", "en"])
        self.assertEqual(["fr"], fake.locales[APP])
        self.assertEqual((APP, ["fr"]), fake.sets[-1])
        self.assertEqual(["ja"], [path.name for path in self.out.iterdir()])
        self.assertTrue((self.out / "ja" / "01.png").is_file())
        self.assertIn("中断しました。ここまでに撮れた画像は、削除せずに残してあります: " + self.shown("ja", "01.png"), self.err.getvalue())

    def test_a_terminate_signal_between_languages_puts_the_languages_back_and_the_handlers_are_given_back(self):
        taken = []
        def terminate():
            taken.append(1)
            if len(taken) == 2:
                os.kill(os.getpid(), signal.SIGTERM)
        before = {name: signal.getsignal(name) for name in (signal.SIGTERM, signal.SIGHUP)}
        fake = self.make(locales={APP: ["fr"]}, on_screencap=terminate)
        with self.assertRaises(SystemExit) as caught:
            self.go(fake, language=["ja", "en"])
        self.assertEqual(128 + int(signal.SIGTERM), caught.exception.code)
        self.assertEqual(["fr"], fake.locales[APP])
        self.assertTrue((self.out / "ja" / "01.png").is_file())
        self.assertEqual(before, {name: signal.getsignal(name) for name in before})

    def test_a_language_that_cannot_be_put_back_after_a_good_run_is_said_with_the_command(self):
        fake = self.make(locales={APP: ["en-GB"]}, set_code=lambda number, tags: 1 if number == 2 else 0)
        result = self.many(fake)
        command = f"{ADB} -s {EMULATOR} shell cmd locale set-app-locales {APP} --locales en-GB"
        self.assertFalse(result["languages"]["restored"])
        self.assertEqual(command, result["languages"]["restore_command"])
        notes = " ".join(result["notes"])
        self.assertIn("元に戻せませんでした。次を実行して戻してください: " + command, notes)
        self.assertNotIn("読み戻して確かめました", notes)
        self.assertEqual(2, len(result["files"]))

    def test_pictures_of_different_languages_that_are_the_same_file_are_pointed_out(self):
        result = self.many(FakeAdb(), languages=("ja", "en", "fr"))
        self.assertEqual([["ja", "en", "fr"]], result["languages"]["identical"])
        note = next(note for note in result["notes"] if "同じ画像になったものがあります" in note)
        for word in ("「ja」、「en」、「fr」", "既定の言語で表示する", "文字のない画面"):
            self.assertIn(word, note)
        fake = FakeAdb(picture_for=lambda tags: distinct_png({"ja": 1, "en": 2, "fr": 1}[tags[0]]))
        result = self.many(fake, languages=("ja", "en", "fr"), out=self.root / "pair")
        self.assertEqual([["ja", "fr"]], result["languages"]["identical"])
        self.assertIn("「ja」、「fr」", next(note for note in result["notes"] if "同じ画像" in note))

    def test_pictures_that_differ_say_nothing_of_the_kind(self):
        result = self.many()
        self.assertNotIn("identical", result["languages"])
        self.assertFalse(any("同じ画像" in note for note in result["notes"]))

    def test_a_picture_that_is_nearly_one_colour_is_named_by_its_language_and_kept(self):
        blank = real_png(*ROOMY, shade=0)
        fake = FakeAdb(picture_for=lambda tags: blank if tags == ["en"] else distinct_png(1))
        result = self.many(fake)
        self.assertEqual(["en"], result["languages"]["nearly_one_color"])
        self.assertEqual(["varied", "nearly_one_color"], [file["content_check"]["state"] for file in result["files"]])
        note = next(note for note in result["notes"] if "ほぼ1色" in note)
        for word in ("次の言語の画像が", "「en」（#000000が100.00%）", "言語ごとに、言語を変えてから撮るまでの待ちは5秒", "--wait を長く", "消さずに残してあります"):
            self.assertIn(word, note)
        self.assertNotIn("「ja」", note)
        self.assertEqual(blank, (self.out / "en" / "01.png").read_bytes())

    def test_a_picture_that_cannot_be_judged_is_named_by_its_language(self):
        fake = FakeAdb(picture_for=lambda tags: png(1080, 2400, 6) if tags == ["en"] else distinct_png(1))
        result = self.many(fake)
        note = next(note for note in result["notes"] if "判定できなかった画像があります" in note)
        self.assertIn("「en」（", note)
        self.assertNotIn("「ja」", note)
        self.assertNotIn("nearly_one_color", result["languages"])

    def test_pictures_of_different_sizes_are_pointed_out_and_the_first_is_the_one_judged(self):
        fake = FakeAdb(picture_for=lambda tags: real_png(300, 2400) if tags == ["en"] else real_png(*ROOMY))
        result = self.many(fake)
        self.assertTrue(any("寸法が言語ごとに違います" in note and "最初の画像" in note for note in result["notes"]))
        self.assertEqual(ROOMY, (result["files"][0]["width"], result["files"][0]["height"]))
        self.assertEqual("listed", result["size"]["state"])

    def test_what_google_play_would_refuse_is_said_once_for_every_picture_and_by_language_for_some(self):
        result = self.many(FakeAdb(picture_for=lambda tags: distinct_png(self.INDEX[tags[0]], color=6)))
        alpha = [note for note in result["notes"] if "アルファ" in note]
        self.assertEqual(1, len(alpha))
        self.assertFalse(alpha[0].startswith("「"))
        result = self.many(FakeAdb(picture_for=lambda tags: distinct_png(1, color=6) if tags == ["ja"] else distinct_png(2)), out=self.root / "some")
        alpha = [note for note in result["notes"] if "アルファ" in note]
        self.assertEqual(1, len(alpha))
        self.assertTrue(alpha[0].startswith("「ja」の画像: "))

    def test_the_result_holds_no_picture_and_no_file_content(self):
        text = json.dumps(self.many())
        self.assertNotIn(PNG.decode("latin-1"), text)
        self.assertLess(len(text), 20000)


DEMO = ["-s", EMULATOR, "shell", "am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command"]
DEMO_SETTING = ["-s", EMULATOR, "shell", "settings"]


class StatusBarTests(LanguageRun):
    """The status bar put in SystemUI's demo mode for the pictures (stage A4), and put back."""

    def bar(self, fake=None, **kwargs):
        return self.go(fake, **{"language": None, "recreate": False, "clean_status_bar": True, **kwargs})

    def changes(self, fake):
        """The calls that change the device or take the picture, in order, in short words."""
        found = []
        for args in fake.args():
            if args[:5] == DEMO[:5] and args[5:9] == DEMO[5:9]:
                found.append(args[9])
            elif args[:4] == DEMO_SETTING and args[4] != "get":
                found.append(" ".join(args[4:5] + args[7:]))
            elif args[2:6] == ["shell", "cmd", "locale", "set-app-locales"]:
                found.append("lang " + (args[8] if len(args) > 7 else "-"))
            elif args[2:] == ["exec-out", "screencap", "-p"]:
                found.append("shot")
        return found

    def test_the_bar_is_put_in_the_demo_mode_once_with_the_fixed_values_and_everything_is_put_back(self):
        result = self.bar()
        fake = self.fake
        self.assertEqual(["put 1", "enter", "clock", "network", "battery", "status", "notifications", "shot", "exit", "delete"], self.changes(fake))
        sent = [args[7:] for args in fake.args() if args[:9] == DEMO[:9]]
        self.assertEqual([android_capture.DEMO_ENTER, *android_capture.DEMO_TIDY, android_capture.DEMO_EXIT], sent)
        self.assertEqual([True], fake.demo_at_shot)
        self.assertEqual((None, False), (fake.demo_setting, fake.in_demo))
        bar = result["status_bar"]
        self.assertEqual((True, True, True), (bar["requested"], bar["changed"], bar["restored"]))
        self.assertEqual({"sysui_demo_allowed": None, "in_demo_mode": False}, bar["original"])
        self.assertNotIn("restore_command", bar)
        self.assertEqual({"clock": "10:10", "wifi_level": 4, "wifi_fully_connected": True, "mobile": "hidden", "battery_level": 100,
                          "battery_plugged": False, "notification_icons": "hidden",
                          "hidden_status_icons": ["volume", "bluetooth", "location", "alarm", "zen", "sync", "tty", "eri", "mute",
                                                  "speakerphone", "managed_profile"]}, bar["fixed"])
        notes = " ".join(result["notes"])
        for word in ("デモモードで固定しました（時刻10:10", "モバイル回線の表示なし", "元の値（未設定）に戻して、読み戻して確かめました",
                     "固定したのはステータスバーの表示だけです", "読み戻していません"):
            self.assertIn(word, notes)
        self.assertNotIn("端末の設定や表示は変えていません", notes)
        self.assertNotIn("写ったまま", notes)
        self.assertEqual("01.png", result["file"]["name"])

    def test_the_fixed_values_are_the_ones_the_broadcasts_send(self):
        tidy = {words[2]: dict(zip(words[4::3], words[5::3])) for words in android_capture.DEMO_TIDY}
        self.assertEqual({"hhmm": "1010"}, tidy["clock"])
        self.assertEqual({"wifi": "show", "level": "4", "fully": "true", "mobile": "hide"}, tidy["network"])
        self.assertEqual({"level": "100", "plugged": "false"}, tidy["battery"])
        self.assertEqual({icon: "hide" for icon in android_capture.DEMO_FIXED["hidden_status_icons"]}, tidy["status"])
        self.assertEqual({"visible": "false"}, tidy["notifications"])
        for words in android_capture.DEMO_TIDY:
            self.assertEqual(["-e", "command"], words[:2])
            self.assertTrue(all(word == "-e" for word in words[::3]), words)
            self.assertEqual(0, len(words) % 3, words)

    def test_each_value_the_setting_had_is_put_back_as_it_was(self):
        for setting, tail in ((None, ["delete"]), ("0", ["put 0"]), ("1", [])):
            with self.subTest(setting):
                result = self.bar(FakeAdb(demo_setting=setting))
                head = [] if setting == "1" else ["put 1"]
                self.assertEqual([*head, "enter", "clock", "network", "battery", "status", "notifications", "shot", "exit", *tail],
                                 self.changes(self.fake))
                self.assertEqual((setting, False), (self.fake.demo_setting, self.fake.in_demo))
                self.assertEqual({"sysui_demo_allowed": setting, "in_demo_mode": False}, result["status_bar"]["original"])
                self.assertTrue(result["status_bar"]["restored"])
                self.assertIn(f"元の値（{'未設定' if setting is None else setting}）に戻して", " ".join(result["notes"]))

    def test_a_bar_already_in_the_demo_mode_stops_the_run_before_anything_is_changed(self):
        for setting in ("1", None):
            with self.subTest(setting):
                fake = FakeAdb(demo_setting=setting, in_demo=True)
                with self.assertRaisesRegex(ValueError, "既にデモモードになっています.*変更せずに中止しました.*--clean-status-bar` なしで撮るか"):
                    self.bar(fake)
                self.assertEqual([], self.changes(fake))
                self.assertEqual((setting, True), (fake.demo_setting, fake.in_demo))
                self.assertFalse(self.out.exists())
                self.assertEqual("", self.err.getvalue())

    def test_a_setting_or_a_dump_that_cannot_be_read_stops_the_run_before_anything_is_changed(self):
        no_line = "SERVICE com.android.systemui/.SystemUIService 1 pid=1 user=0\n  Client:\n    DemoModeController state -\n"
        # What the emulator answered for about a minute after sys.boot_completed (seen 2026-12-10).
        booting = "SERVICE com.android.systemui/.SystemUIService 6657690 pid=805 user=0\n  Client:\n    Failure while dumping the service: java.io.IOException: Timeout\n"
        unread = "状態を読めませんでした.*起動した直後.*1分ほど待って.*何も変えていません"
        cases = ((FakeAdb(demo_setting="2"), "想定外の値"), (FakeAdb(demo_setting="true"), "想定外の値"), (FakeAdb(demo_setting=""), "想定外の値"),
                 (FakeAdb(settings_code=lambda words: 1 if words[0] == "get" else 0), "想定外の値"),
                 (FakeAdb(dump_text=""), unread), (FakeAdb(dump_text=no_line + "      isInDemoMode=false\n"), unread),
                 (FakeAdb(dump_text=no_line + "      isInDemoMode=false\n      isInDemoMode=false\n      isDemoModeAllowed=false\n"), unread),
                 (FakeAdb(dump_text=no_line + "      isInDemoMode=maybe\n      isDemoModeAllowed=false\n"), unread),
                 (FakeAdb(dump_text="No services found for: com.android.systemui/.SystemUIService\n"), unread), (FakeAdb(dump_text=booting), unread))
        for fake, word in cases:
            with self.subTest(word=word, setting=fake.demo_setting, dump=fake.dump_text):
                with self.assertRaisesRegex(ValueError, word):
                    self.bar(fake)
                self.assertEqual([], self.changes(fake))
                self.assertFalse(self.out.exists())

    def test_a_phone_is_refused_even_with_allow_physical_before_any_call_to_it(self):
        fake = FakeAdb(rows=((PHONE, "device"),))
        with self.assertRaisesRegex(ValueError, "エミュレータだけ.*--allow-physical を付けても変えません"):
            self.bar(fake, serial=PHONE, allow_physical=True)
        self.assertEqual([["version"], ["devices", "-l"]], fake.args())

    def test_the_way_back_is_printed_once_before_the_first_change(self):
        seen = []
        fake = FakeAdb(settings_code=lambda words: (words[0] != "get" and seen.append(self.err.getvalue())) or 0)
        self.bar(fake)
        command = (f"{ADB} -s {EMULATOR} shell settings put global sysui_demo_allowed 1 && {ADB} -s {EMULATOR} shell am broadcast -a "
                   f"com.android.systemui.demo -e command exit && {ADB} -s {EMULATOR} shell settings delete global sysui_demo_allowed")
        self.assertEqual(1, seen[0].count(command))  # Already printed when the setting is first changed.
        self.assertEqual(1, self.err.getvalue().count("[device-capture]"))
        self.assertIn("変える前の sysui_demo_allowed: 未設定。途中で強制終了したときは、次で元に戻せます: " + command, self.err.getvalue())

    def test_the_commands_that_put_the_bar_back_by_hand_allow_first_and_put_the_setting_back_last(self):
        head = f"/sdk/adb -s {EMULATOR} shell"
        allow, leave = f"{head} settings put global sysui_demo_allowed 1", f"{head} am broadcast -a com.android.systemui.demo -e command exit"
        for original, tail in ((None, [f"{head} settings delete global sysui_demo_allowed"]), ("0", [f"{head} settings put global sysui_demo_allowed 0"]), ("1", [])):
            with self.subTest(original):
                self.assertEqual(" && ".join([allow, leave, *tail]), android_capture.bar_restore_command(Path("/sdk/adb"), EMULATOR, original))
        self.assertTrue(android_capture.bar_restore_command(Path("/my sdk/adb"), EMULATOR, None).startswith("'/my sdk/adb' -s "))

    def test_a_failed_picture_still_takes_the_bar_out_and_puts_the_setting_back_after_it(self):
        fake = FakeAdb(screencap_code=1)
        with self.assertRaisesRegex(ValueError, "画面を撮れませんでした") as caught:
            self.bar(fake)
        self.assertNotIn("ステータスバーを元に戻せませんでした", str(caught.exception))
        self.assertEqual(["exit", "delete"], self.changes(fake)[-2:])
        self.assertEqual((None, False), (fake.demo_setting, fake.in_demo))
        self.assertFalse(self.out.exists())

    def test_an_interrupt_and_a_terminate_or_hang_up_signal_put_the_bar_back_and_the_handlers_are_given_back(self):
        def stop():
            raise KeyboardInterrupt()
        fake = FakeAdb(on_screencap=stop)
        with self.assertRaises(KeyboardInterrupt):
            self.bar(fake)
        self.assertEqual((None, False), (fake.demo_setting, fake.in_demo))
        for number in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(number):
                before = {name: signal.getsignal(name) for name in (signal.SIGTERM, signal.SIGHUP)}
                fake = FakeAdb(demo_setting="0", on_screencap=lambda number=number: os.kill(os.getpid(), number))
                with self.assertRaises(SystemExit) as caught:
                    self.bar(fake)
                self.assertEqual(128 + int(number), caught.exception.code)
                self.assertEqual(("0", False), (fake.demo_setting, fake.in_demo))
                self.assertEqual(["exit", "put 0"], self.changes(fake)[-2:])
                self.assertEqual(before, {name: signal.getsignal(name) for name in before})

    def test_a_signal_before_the_bar_was_changed_changes_nothing(self):
        fake = FakeAdb(settings_code=lambda words: os.kill(os.getpid(), signal.SIGTERM) if words[0] == "get" else 0)
        with self.assertRaises(SystemExit):
            self.bar(fake)
        self.assertEqual([], self.changes(fake))

    def test_exit_comes_before_the_setting_and_a_bar_that_stays_in_the_demo_mode_keeps_the_setting_and_gives_the_way_back(self):
        fake = FakeAdb(ignore_exit=True)
        result = self.bar(fake)
        command = android_capture.bar_restore_command(Path(ADB), EMULATOR, None)
        self.assertEqual(["exit"], self.changes(fake)[-1:])  # The setting is not put back while the bar is still fixed.
        self.assertEqual(("1", True), (fake.demo_setting, fake.in_demo))
        dumps = [args for args in fake.args() if args[2:] == android_capture.DEMO_DUMP]
        self.assertEqual(3 + android_capture.DEMO_TRIES, len(dumps))  # The check, the two waits on the way in, and every read on the way out.
        bar = result["status_bar"]
        self.assertEqual((True, False, command), (bar["changed"], bar["restored"], bar["restore_command"]))
        self.assertIn("撮影後に元へ戻せませんでした。次を実行して戻してください: " + command, " ".join(result["notes"]))
        self.assertNotIn("読み戻して確かめました", " ".join(result["notes"]))
        # The commands given do bring it back, in that order, on a SystemUI that acts as the emulator did.
        fake.ignore_exit = False
        with patch("android_capture.subprocess.run", fake):
            for part in command.split(" && "):
                android_capture.adb(Path(ADB), part.split()[1:], 15)
        self.assertEqual((None, False), (fake.demo_setting, fake.in_demo))

    def test_the_setting_put_back_first_would_leave_the_bar_fixed(self):
        # The order matters on the device: with the setting gone, SystemUI ignores `exit` and stays in the demo mode.
        fake = FakeAdb(demo_setting="1", in_demo=True)
        with patch("android_capture.subprocess.run", fake):
            android_capture.write_demo_allowed(Path(ADB), EMULATOR, None)
            android_capture.demo_broadcast(Path(ADB), EMULATOR, android_capture.DEMO_EXIT)
        self.assertEqual((None, True), (fake.demo_setting, fake.in_demo))

    def test_a_bar_that_does_not_enter_stops_before_the_picture_and_is_put_back(self):
        fake = FakeAdb(ignore_enter=True)
        with self.assertRaisesRegex(ValueError, "デモモードに入れませんでした.*撮らずに中止しました"):
            self.bar(fake)
        self.assertEqual(["put 1", "enter", "exit", "delete"], self.changes(fake))
        self.assertEqual((None, False), (fake.demo_setting, fake.in_demo))
        self.assertFalse(self.out.exists())

    def test_systemui_taking_the_setting_late_is_waited_for_and_one_that_never_takes_it_stops(self):
        fake = FakeAdb(allowed_lag=3)
        result = self.bar(fake)
        self.assertTrue(result["status_bar"]["restored"])
        self.assertEqual([True], fake.demo_at_shot)
        self.assertIn(unittest.mock.call(android_capture.DEMO_POLL), self.sleep.call_args_list)
        fake = FakeAdb(allowed_lag=android_capture.DEMO_TRIES + 5)
        with self.assertRaisesRegex(ValueError, "許可しましたが、SystemUIが受け取りませんでした"):
            self.bar(fake)
        self.assertNotIn("shot", self.changes(fake))
        self.assertNotIn("enter", self.changes(fake))
        self.assertEqual((None, False), (fake.demo_setting, fake.in_demo))

    def test_the_settle_waits_come_after_entering_and_after_the_values(self):
        order = []
        fake = FakeAdb(on_demo=lambda command: order.append(command), on_screencap=lambda: order.append("shot"))
        self.fake, self.err = fake, io.StringIO()
        with patch("android_capture.time.sleep", side_effect=lambda seconds: order.append(seconds)), patch("sys.stderr", self.err):
            self.run_shot(fake, app=APP, clean_status_bar=True)
        settle = android_capture.DEMO_SETTLE
        self.assertEqual(["enter", settle, "clock", "network", "battery", "status", "notifications", settle, "shot", "exit"], order)
        self.assertGreaterEqual(settle, 1)

    def test_a_broadcast_or_a_setting_that_fails_stops_the_run_and_what_cannot_be_put_back_is_named(self):
        fake = FakeAdb(broadcast_code=1)
        with self.assertRaisesRegex(ValueError, "指示を送れませんでした.*さらに、ステータスバーを元に戻せませんでした。次を実行して戻してください: ") as caught:
            self.bar(fake)
        self.assertIn(android_capture.bar_restore_command(Path(ADB), EMULATOR, None), str(caught.exception))
        self.assertEqual("1", fake.demo_setting)  # Kept allowed, so the `exit` of the way back is acted on.
        for text in ("Broadcasting: Intent { act=com.android.systemui.demo }\n", ""):
            with self.subTest(text):
                fake = FakeAdb(broadcast_text=text)
                with self.assertRaisesRegex(ValueError, "指示を送れませんでした"):
                    self.bar(fake)
        fake = FakeAdb(settings_code=lambda words: 1 if words[0] == "put" else 0)
        with self.assertRaisesRegex(ValueError, "設定（sysui_demo_allowed）を変えられませんでした") as caught:
            self.bar(fake)
        self.assertNotIn("元に戻せませんでした", str(caught.exception))
        self.assertEqual((None, False), (fake.demo_setting, fake.in_demo))
        self.assertFalse(self.out.exists())

    def test_a_setting_that_does_not_read_back_as_it_was_is_not_called_restored(self):
        fake = FakeAdb(settings_code=lambda words: 1 if words[0] == "delete" else 0)
        result = self.bar(fake)
        self.assertFalse(result["status_bar"]["restored"])
        self.assertEqual(android_capture.bar_restore_command(Path(ADB), EMULATOR, None), result["status_bar"]["restore_command"])
        self.assertFalse(fake.in_demo)

    def test_a_put_back_that_answers_well_but_does_not_hold_is_found_by_the_readback(self):
        for setting, words in ((None, "delete"), ("0", "put")):
            with self.subTest(setting=setting):
                fake = FakeAdb(demo_setting=setting, keep_setting=lambda sent, first=words: sent[0] == first and sent[-1] != "1")
                result = self.bar(fake, out=self.root / f"kept-{words}")
                self.assertEqual("1", fake.demo_setting)
                self.assertFalse(result["status_bar"]["restored"])
                self.assertEqual(android_capture.bar_restore_command(Path(ADB), EMULATOR, setting), result["status_bar"]["restore_command"])
                self.assertTrue(any("元へ戻せませんでした" in note for note in result["notes"]))
                self.assertFalse(fake.in_demo)

    def test_without_the_flag_nothing_about_the_bar_is_called_or_said(self):
        for number, options in enumerate(({}, {"language": ["ja"], "recreate": True}, {"language": ["ja", "en"], "recreate": True})):
            with self.subTest(options):
                fake = FakeAdb(picture_for=lambda tags: distinct_png({"ja": 1, "en": 2}.get(tags[0], 3) if tags else 3))
                result = self.go(fake, **{"language": None, "recreate": False, "out": self.root / f"plain{number}", **options})
                self.assertEqual([], [args for args in fake.args() if args[2:4] in (["shell", "settings"], ["shell", "dumpsys"], ["shell", "am"])])
                self.assertNotIn("status_bar", result)
                self.assertIn("写ったまま", " ".join(result["notes"]))

    def test_several_languages_are_shot_inside_one_demo_mode_and_the_languages_are_put_back_before_it_ends(self):
        fake = FakeAdb(locales={APP: ["fr"]}, picture_for=lambda tags: distinct_png({"ja": 1, "en": 2}.get(tags[0], 3)))
        result = self.go(fake, language=["ja", "en"], clean_status_bar=True)
        self.assertEqual(["put 1", "enter", "clock", "network", "battery", "status", "notifications", "lang ja", "shot", "lang en", "shot",
                          "lang fr", "exit", "delete"], self.changes(fake))
        self.assertEqual([True, True], fake.demo_at_shot)
        self.assertEqual((["fr"], None, False), (fake.locales[APP], fake.demo_setting, fake.in_demo))
        self.assertTrue(result["status_bar"]["restored"])
        self.assertTrue(result["languages"]["restored"])
        notes = " ".join(result["notes"])
        self.assertIn("デモモードで固定しました", notes)
        self.assertIn("端末全体の言語は変えていません", notes)
        self.assertNotIn("写ったまま", notes)
        self.assertEqual(2, self.err.getvalue().count("[device-capture]"))
        self.assertLess(self.err.getvalue().index("ステータスバーを一時的に"), self.err.getvalue().index("アプリ「"))

    def test_one_language_and_the_bar_keep_the_one_language_shape(self):
        result = self.go(FakeAdb(), clean_status_bar=True)
        self.assertEqual(("ja", ["ja"], True), (result["language"]["requested"], result["language"]["applied"], result["language"]["restored"]))
        self.assertTrue(result["status_bar"]["restored"])
        self.assertEqual("01.png", result["file"]["name"])

    def test_a_failure_part_way_through_the_languages_puts_back_the_languages_and_then_the_bar(self):
        fake = FakeAdb(locales={APP: ["fr"]}, ignore_set=lambda number: number == 1)
        with self.assertRaisesRegex(ValueError, "言語「en」の撮影で止まりました.*削除せずに残してあります") as caught:
            self.go(fake, language=["ja", "en"], clean_status_bar=True)
        self.assertNotIn("ステータスバーを元に戻せませんでした", str(caught.exception))
        self.assertEqual(["lang fr", "exit", "delete"], self.changes(fake)[-3:])
        self.assertEqual((["fr"], None, False), (fake.locales[APP], fake.demo_setting, fake.in_demo))
        self.assertTrue((self.out / "ja" / "01.png").is_file())

    def test_a_terminate_signal_between_languages_puts_back_both_and_gives_the_handlers_back(self):
        before = {name: signal.getsignal(name) for name in (signal.SIGTERM, signal.SIGHUP)}
        taken = []
        def terminate():
            taken.append(1)
            if len(taken) == 2:
                os.kill(os.getpid(), signal.SIGTERM)
        fake = FakeAdb(locales={APP: ["fr"]}, on_screencap=terminate, picture_for=lambda tags: distinct_png({"ja": 1, "en": 2}.get(tags[0], 3)))
        with self.assertRaises(SystemExit) as caught:
            self.go(fake, language=["ja", "en"], clean_status_bar=True)
        self.assertEqual(128 + int(signal.SIGTERM), caught.exception.code)
        self.assertEqual((["fr"], None, False), (fake.locales[APP], fake.demo_setting, fake.in_demo))
        self.assertEqual(["lang fr", "exit", "delete"], self.changes(fake)[-3:])
        self.assertEqual(before, {name: signal.getsignal(name) for name in before})

    def test_when_neither_can_be_put_back_the_error_gives_both_ways_back(self):
        def broken_exit(command):
            if command == "exit":
                fake.broadcast_code = 1
        fake = FakeAdb(locales={APP: ["fr"]}, screencap_code=1, on_demo=broken_exit,
                       set_code=lambda number, tags: 1 if tags == ["fr"] else 0)
        with self.assertRaises(ValueError) as caught:
            self.go(fake, language=["ja"], clean_status_bar=True)
        text = str(caught.exception)
        self.assertIn("画面を撮れませんでした", text)
        self.assertIn(android_capture.restore_command(Path(ADB), EMULATOR, APP, ["fr"]), text)
        self.assertIn("ステータスバーを元に戻せませんでした。次を実行して戻してください: " + android_capture.bar_restore_command(Path(ADB), EMULATOR, None), text)
        self.assertLess(text.index("アプリの言語を元に戻せませんでした"), text.index("ステータスバーを元に戻せませんでした"))

    def test_an_interrupt_with_a_bar_that_cannot_be_put_back_prints_the_way_back(self):
        def stop():
            raise KeyboardInterrupt()
        fake = FakeAdb(on_screencap=stop, ignore_exit=True)
        with self.assertRaises(KeyboardInterrupt):
            self.bar(fake)
        self.assertIn("ステータスバーを元に戻せませんでした。次を実行して戻してください: " + android_capture.bar_restore_command(Path(ADB), EMULATOR, None),
                      self.err.getvalue())


class AppLanguageShapeTests(unittest.TestCase):
    """The three calls that read the app's APK files (stage A5), and nothing like them."""

    def test_the_apk_calls_are_allowed_only_in_these_forms(self):
        s = ["-s", EMULATOR]
        for args in ([*s, "shell", "pm", "path", APP], [*s, "shell", "stat", "-c", "%s", BASE], [*s, "exec-out", "cat", BASE],
                     [*s, "exec-out", "cat", SPLIT_JA], [*s, "exec-out", "cat", "/system_ext/priv-app/SettingsGoogle/SettingsGoogle.apk"],
                     ["-s", PHONE, "shell", "pm", "path", APP]):
            self.assertTrue(allowed_shape(args), args)
        for args in ([*s, "shell", "pm", "path"], [*s, "shell", "pm", "path", APP, "--user", "0"], [*s, "shell", "pm", "path", "a;b.c"],
                     [*s, "shell", "pm", "path", "app"], [*s, "shell", "pm", "list", "packages"], [*s, "shell", "pm", "clear", APP],
                     [*s, "shell", "pm", "uninstall", APP], [*s, "shell", "pm", "path", APP, ";", "reboot"], [*s, "shell", "stat", BASE],
                     [*s, "shell", "stat", "-c", "%n", BASE], [*s, "shell", "stat", "-c", "%s", BASE, BASE], [*s, "shell", "stat", "-c", "%s", "/sdcard/a"],
                     [*s, "shell", "stat", "-c", "%s"], [*s, "exec-out", "cat"], [*s, "exec-out", "cat", BASE, BASE], [*s, "exec-out", "cat", "/sdcard/a"],
                     [*s, "exec-out", "cat", "base.apk"], [*s, "exec-out", "cat", "data/app/base.apk"], [*s, "exec-out", "cat", "/data/app/../../sdcard/x.apk"],
                     [*s, "exec-out", "cat", "/data/./app/base.apk"], [*s, "exec-out", "cat", "/data/app/.."], [*s, "exec-out", "cat", "/data//app/base.apk"],
                     [*s, "exec-out", "cat", "/data/app/a b.apk"], [*s, "exec-out", "cat", "/data/app/a;reboot.apk"], [*s, "exec-out", "cat", "/data/app/$(id).apk"],
                     [*s, "exec-out", "cat", "/data/app/`id`.apk"], [*s, "exec-out", "cat", "/data/app/a\n.apk"], [*s, "exec-out", "cat", "/data/app/a*.apk"],
                     [*s, "exec-out", "cat", "/data/app/a|b.apk"], [*s, "exec-out", "cat", "/data/app/a>b.apk"], [*s, "exec-out", "cat", "/data/app/a&b.apk"],
                     [*s, "exec-out", "cat", "/data/app/base.apk/"], [*s, "exec-out", "cat", "/data/app/base.apk.bak"], [*s, "exec-out", "cat", "-n", BASE],
                     [*s, "exec-out", "cat", "/" + "a/" * 40 + "b.apk"], [*s, "exec-out", "cat", "/" + "a" * 256 + ".apk"], [*s, "shell", "cat", BASE],
                     [*s, "exec-out", "head", BASE], ["exec-out", "cat", BASE], [*s, "exec-out", "cat", None], [*s, "exec-out", "cat", Path(BASE)]):
            self.assertFalse(allowed_shape(args), args)


class FindAapt2Tests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def tool(self, sdk, version, mode=0o755, name="aapt2"):
        folder = self.root / sdk / "build-tools" / version
        folder.mkdir(parents=True)
        (folder / name).write_text("#!/bin/sh\n")
        (folder / name).chmod(mode)
        return folder / name

    def test_the_newest_build_tools_of_the_first_sdk_that_has_one_is_used(self):
        for version in ("34.0.0", "36.0.0-rc1", "36.0.0", "35.0.0", "9.0.0"):
            self.tool("first", version)
        (self.root / "first" / "build-tools" / "latest").mkdir()
        (self.root / "first" / "build-tools" / "99").mkdir()
        for name in ("40.0.0.bak", "41.0.0 2", "42.0.0-preview"):
            self.tool("first", name)
        self.tool("second", "37.0.0")
        environ = {"ANDROID_HOME": str(self.root / "first"), "ANDROID_SDK_ROOT": str(self.root / "second")}
        found = android_capture.find_aapt2(environ, home=self.root / "home")
        self.assertEqual({"path": self.root / "first" / "build-tools" / "36.0.0" / "aapt2", "build_tools": "36.0.0"}, found)
        self.tool("first", "36.1.0-rc2")
        self.assertEqual("36.1.0-rc2", android_capture.find_aapt2(environ, home=self.root / "home")["build_tools"])

    def test_the_folders_are_those_of_adb_in_the_same_order_and_path_is_never_searched(self):
        self.tool("home/Library/Android/sdk", "33.0.1")
        self.tool("elsewhere", "37.0.0")
        found = android_capture.find_aapt2({"PATH": str(self.root / "elsewhere" / "build-tools" / "37.0.0")}, home=self.root / "home")
        self.assertEqual("33.0.1", found["build_tools"])
        self.assertIsNone(android_capture.find_aapt2({"PATH": str(self.root / "elsewhere" / "build-tools" / "37.0.0")}, home=self.root / "nobody"))

    def test_an_aapt2_that_cannot_be_trusted_is_passed_over(self):
        self.tool("sdk", "36.0.0", mode=0o775)
        self.tool("sdk", "35.0.0", mode=0o644)
        (self.root / "sdk" / "build-tools" / "34.0.0").mkdir()
        self.tool("sdk", "33.0.0")
        self.assertEqual("33.0.0", android_capture.find_aapt2({"ANDROID_HOME": str(self.root / "sdk")}, home=self.root / "home")["build_tools"])
        self.assertIsNone(android_capture.find_aapt2({"ANDROID_HOME": str(self.root / "none")}, home=self.root / "home"))


class AppLanguageMatchTests(unittest.TestCase):
    def check(self, language, locales):
        return android_capture.match_app_language(language, locales)

    def test_the_tag_itself_is_listed_in_any_case_and_under_androids_old_codes(self):
        for language, locales, entry in (("ja", ["fr", "ja"], "ja"), ("zh-TW", ["zh-tw"], "zh-tw"), ("sr-Latn", ["sr", "sr-Latn"], "sr-Latn"),
                                         ("he", ["iw"], "iw"), ("id", ["in"], "in"), ("yi", ["ji"], "ji"), ("fil", ["tl"], "tl"),
                                         ("iw", ["he"], "he"), ("he-IL", ["iw-IL"], "iw-IL"), ("es-419", ["es", "es-419"], "es-419")):
            with self.subTest(language):
                self.assertEqual({"app_language": "listed", "matched_locale": entry}, self.check(language, locales))

    def test_the_same_language_in_another_form_is_another_variant_with_the_forms_named(self):
        for language, locales, same in (("en-US", ["en-AU", "en-GB", "ja"], ["en-AU", "en-GB"]), ("es-MX", ["es-419"], ["es-419"]),
                                        ("zh-TW", ["zh-CN", "ja"], ["zh-CN"]), ("en", ["en-GB"], ["en-GB"]), ("en-GB", ["en"], ["en"]),
                                        ("he-IL", ["iw"], ["iw"]), ("zh-Hant-TW", ["zh-TW"], ["zh-TW"])):
            with self.subTest(language):
                self.assertEqual({"app_language": "other_variant", "matched_locale": None, "same_language": same}, self.check(language, locales))

    def test_a_language_the_list_does_not_have_is_not_listed(self):
        for language, locales in (("de", ["ja", "en-GB"]), ("tlh", ["ja"]), ("ja", []), ("fi", ["tl", "fil"]), ("i", ["in"]), ("en", ["eng"])):
            with self.subTest(language):
                self.assertEqual({"app_language": "not_listed", "matched_locale": None}, self.check(language, locales))


class AppLanguageShotTests(LanguageRun):
    """The app's language list is read from its APK files before anything is changed, and never stops a shot."""
    PM = ["-s", EMULATOR, "shell", "pm", "path", APP]

    def read(self, fake=None, **kwargs):
        self.copies = []
        fake = fake or FakeAdb()
        spy = fake.on_cat
        def seen(handle):
            self.copies.append(Path(handle.name))
            if spy is not None:
                spy(handle)
        fake.on_cat = seen
        return self.go(fake, aapt2=TOOL, **kwargs)

    def assert_no_copy_left(self):
        for copy in self.copies:
            self.assertFalse(copy.exists(), copy)
            self.assertFalse(copy.parent.exists(), copy.parent)
            self.assertTrue(copy.parent.name.startswith("storegate-apk-"))
            self.assertEqual((self.root / "tmp").resolve(), copy.parent.parent.resolve())
            for guarded in (self.out, self.workspace, self.playbook):
                self.assertNotIn(guarded.resolve(), copy.resolve().parents)
        self.assertEqual([], [path for path in self.out.rglob("*") if path.suffix != ".png" and path.is_file()] if self.out.exists() else [])

    def test_the_apk_files_are_read_before_anything_is_changed_and_the_copies_are_removed(self):
        fake = FakeAdb(apks={BASE: "'--_--' 'ja' 'fr'"})
        result = self.read(fake)
        self.assertEqual(self.calls(self.PM, ["-s", EMULATOR, "shell", "stat", "-c", "%s", BASE], ["-s", EMULATOR, "exec-out", "cat", BASE],
                                    [*self.S, "get-app-locales", APP], [*self.S, "set-app-locales", APP, "--locales", "ja"],
                                    [*self.S, "get-app-locales", APP], ["-s", EMULATOR, "shell", "pidof", APP],
                                    ["-s", EMULATOR, "exec-out", "screencap", "-p"], [*self.S, "set-app-locales", APP],
                                    [*self.S, "get-app-locales", APP]), fake.args())
        (argv, kwargs), = fake.aapt2_calls()
        self.assertEqual([AAPT2, "dump", "badging", str(self.copies[0])], argv)
        self.assertIs(False, kwargs["shell"])
        self.assertEqual(subprocess.DEVNULL, kwargs["stdin"])
        self.assertEqual("/usr/bin:/bin", kwargs["env"]["PATH"])
        self.assertEqual({"HOME", "PATH"}, set(kwargs["env"]))
        self.assertTrue(isinstance(kwargs["timeout"], int) and kwargs["timeout"] > 0)
        self.assert_no_copy_left()
        self.assertEqual(["01.png"], [path.name for path in self.out.iterdir()])
        language = result["language"]
        self.assertEqual(("listed", "ja", ["fr", "ja"]), (language["app_language"], language["matched_locale"], language["app_languages"]))
        self.assertEqual({"state": "read", "default_resources": True, "apk_files": ["base.apk"], "aapt2": AAPT2, "build_tools": "36.0.0"},
                         language["app_languages_check"])
        notes = " ".join(result["notes"])
        for word in ("どれもアプリが持つ言語の一覧（APKの資源にある言語）にありました", "ライブラリの資源も入るため"):
            self.assertIn(word, notes)
        self.assertNotIn("確認できませんでした", notes)
        json.dumps(result)

    def test_every_split_is_read_and_a_language_only_a_split_has_is_listed(self):
        abi = BASE.replace("base.apk", "split_config.arm64_v8a.apk")
        fake = FakeAdb(apks={BASE: "'--_--' 'es-419'", SPLIT_JA: "'ja'", abi: ""},
                       picture_for=lambda tags: distinct_png({"ja": 1, "fr": 2}.get(tags[0], 3) if tags else 4))
        result = self.read(fake, language=["ja", "fr"])
        self.assertEqual([["-s", EMULATOR, "exec-out", "cat", path] for path in (BASE, SPLIT_JA, abi)],
                         [args for args in fake.args() if args[2:4] == ["exec-out", "cat"]])
        self.assertEqual(3, len(fake.aapt2_calls()))
        self.assert_no_copy_left()
        languages = result["languages"]
        self.assertEqual([{"requested": "ja", "applied": ["ja"], "app_language": "listed", "matched_locale": "ja"},
                          {"requested": "fr", "applied": ["fr"], "app_language": "not_listed", "matched_locale": None}], languages["items"])
        self.assertEqual(["es-419", "ja"], languages["app_languages"])
        self.assertEqual(["base.apk", "split_config.ja.apk", "split_config.arm64_v8a.apk"], languages["app_languages_check"]["apk_files"])
        notes = " ".join(result["notes"])
        for word in ("3個のAPK（ベースと分割APK）で入っているため、すべてを読みました", "端末に入っていない分割APKの言語は一覧に出ず", "「fr」 は、アプリが持つ言語の一覧"):
            self.assertIn(word, notes)

    def test_a_language_the_list_does_not_have_is_shot_all_the_same_and_named(self):
        fake = FakeAdb(apks={BASE: "'--_--' 'ja'"})
        result = self.read(fake, language=["de"])
        self.assertEqual([["de"]], fake.shot_with)
        self.assertEqual([(APP, ["de"]), (APP, [])], fake.sets)
        self.assertTrue((self.out / "01.png").is_file())
        self.assertEqual(("not_listed", None, True), (result["language"]["app_language"], result["language"]["matched_locale"], result["language"]["restored"]))
        notes = " ".join(result["notes"])
        for word in ("「de」 は、アプリが持つ言語の一覧（APKの資源にある言語）にありません", "既定の資源（言語の指定のない資源）で表示します", "撮るのは止めていません", "一覧: ja"):
            self.assertIn(word, notes)
        self.assertNotIn("どれも", notes)
        self.assertNotIn("個のAPK", notes)

    def test_a_base_and_one_split_are_two_files_and_said_so(self):
        result = self.read(FakeAdb(apks={BASE: "'--_--'", SPLIT_JA: "'ja'"}))
        self.assertEqual(["base.apk", "split_config.ja.apk"], result["language"]["app_languages_check"]["apk_files"])
        self.assertIn("2個のAPK（ベースと分割APK）で入っているため、すべてを読みました", " ".join(result["notes"]))

    def test_the_same_language_in_another_form_is_named_with_the_forms_the_list_has(self):
        result = self.read(FakeAdb(apks={BASE: "'--_--' 'en-GB' 'en-AU' 'ja'"}), language=["en-US"])
        self.assertEqual({"app_language": "other_variant", "matched_locale": None, "same_language": ["en-AU", "en-GB"]},
                         {key: result["language"][key] for key in ("app_language", "matched_locale", "same_language")})
        notes = " ".join(result["notes"])
        self.assertIn("「en-US」（一覧にあるのは en-AU、en-GB） は、アプリが持つ言語の一覧に、同じ言語の別の地域や字体の分だけがあります", notes)
        self.assertNotIn("にありません", notes)

    def test_androids_old_codes_count_as_the_new_ones(self):
        fake = FakeAdb(apks={BASE: "'--_--' 'iw' 'in' 'tl' 'ji'"}, picture_for=lambda tags: distinct_png(len(tags[0]) if tags else 9))
        result = self.read(fake, language=["he", "id", "fil", "yi"])
        self.assertEqual(["iw", "in", "tl", "ji"], [item["matched_locale"] for item in result["languages"]["items"]])
        self.assertIn("どれもアプリが持つ言語の一覧", " ".join(result["notes"]))

    def test_an_app_with_only_default_resources_has_an_empty_list(self):
        result = self.read(FakeAdb(apks={BASE: "'--_--'"}))
        self.assertEqual(([], True, "not_listed"), (result["language"]["app_languages"], result["language"]["app_languages_check"]["default_resources"],
                                                    result["language"]["app_language"]))
        notes = " ".join(result["notes"])
        self.assertIn("このアプリの資源には言語の指定のない既定の資源しかなく（一覧: なし）、「ja」 も既定の資源で表示されます", notes)
        self.assertNotIn("にありません", notes)

    def test_an_entry_that_is_not_a_language_is_counted_and_said(self):
        result = self.read(FakeAdb(apks={BASE: "'--_--' 'ja' 'b+sr+Latn' 'x'"}))
        self.assertEqual(["ja"], result["language"]["app_languages"])
        self.assertEqual(2, result["language"]["app_languages_check"]["unread_entries"])
        self.assertIn("言語の形として読めない項目が2個", " ".join(result["notes"]))

    def unchecked(self, fake, reason, **kwargs):
        """The list could not be read: the picture is still taken and the language put back, nothing is left, and the result
        and the notes say why."""
        result = self.read(fake, **kwargs)
        self.assertEqual([["ja"]], fake.shot_with)
        self.assertEqual([(APP, ["ja"]), (APP, [])], fake.sets)
        self.assert_no_copy_left()
        language = result["language"]
        self.assertEqual(("unchecked", None, None), (language["app_language"], language["matched_locale"], language["app_languages"]))
        self.assertEqual({"state": "unchecked", "reason": reason, "message": android_capture.NOT_READ[reason]}, language["app_languages_check"])
        self.assertIn(f"アプリが持つ言語は確認できませんでした（{android_capture.NOT_READ[reason]}）", " ".join(result["notes"]))
        return fake

    def test_no_aapt2_reads_nothing_from_the_device(self):
        fake = FakeAdb()
        result = self.go(fake)
        self.assertNotIn(self.PM, fake.args())
        self.assertEqual([], fake.aapt2_calls())
        self.assertEqual("no_aapt2", result["language"]["app_languages_check"]["reason"])

    def test_an_answer_of_pm_path_that_is_not_the_expected_form_is_not_read_and_its_paths_never_reach_adb(self):
        many = "".join(f"package:/data/app/x/split_{number}.apk\n" for number in range(51))
        for text, code, reason in (("", 1, "apk_path"), ("", 0, "apk_path"), ("package:/data/app/a;reboot.apk\n", 0, "apk_path"),
                                   (f"package:{BASE}\nWARNING: linker\n", 0, "apk_path"), (f"package:{BASE}\n", 1, "apk_path"),
                                   ("package:relative/base.apk\n", 0, "apk_path"), (many, 0, "too_many_files")):
            with self.subTest(text[:40], code=code):
                fake = self.unchecked(FakeAdb(pm_text=text, pm_code=code), reason, out=self.root / f"pm-{reason}-{code}-{len(text)}")
                self.assertEqual([self.PM], [args for args in fake.args() if args[2:3] == ["shell"] and args[3] in ("pm", "stat")])
                self.assertNotIn("cat", json.dumps(fake.args()))

    def test_a_size_that_cannot_be_read_or_is_too_big_or_finds_no_room_copies_nothing(self):
        for options, reason in (({"stat_text": "nope\n"}, "apk_size"), ({"stat_text": f"{android_capture.APK_BYTES_MAX + 1}\n"}, "too_large"),
                                ({"stat_text": "9" * 16}, "apk_size")):
            with self.subTest(reason):
                fake = self.unchecked(FakeAdb(**options), reason, out=self.root / f"size-{reason}-{len(options['stat_text'])}")
                self.assertNotIn("cat", json.dumps(fake.args()))
        with patch("android_capture.shutil.disk_usage", return_value=shutil._ntuple_diskusage(10, 10, 0)):
            fake = self.unchecked(FakeAdb(), "no_space", out=self.root / "room")
        self.assertNotIn("cat", json.dumps(fake.args()))

    def test_a_copy_that_fails_or_comes_out_short_is_not_read(self):
        for options in ({"cat_code": 1}, {"cat_short": True}):
            with self.subTest(options):
                fake = self.unchecked(FakeAdb(**options), "copy", out=self.root / f"copy-{len(str(options))}")
                self.assertEqual([], fake.aapt2_calls())

    def test_an_aapt2_that_fails_or_answers_otherwise_is_not_read(self):
        for options in ({"aapt2_code": 1}, {"apks": {BASE: None}}, {"aapt2_text": "locales: 'ja'\nlocales: 'fr'\n"},
                        {"aapt2_raises": OSError("x")}, {"aapt2_raises": subprocess.TimeoutExpired([AAPT2], 60)}):
            with self.subTest(options):
                self.unchecked(FakeAdb(**options), "aapt2", out=self.root / f"aapt2-{len(str(options))}")

    def test_an_adb_call_that_times_out_and_a_temporary_folder_that_cannot_be_made_are_not_read(self):
        def late(handle):
            raise subprocess.TimeoutExpired([ADB], 60)
        self.unchecked(FakeAdb(on_cat=late), "adb", out=self.root / "late")
        with patch("android_capture.tempfile.mkdtemp", side_effect=PermissionError("x")):
            fake = self.unchecked(FakeAdb(), "temporary", out=self.root / "nowhere")
        self.assertNotIn("cat", json.dumps(fake.args()))

    def test_an_interrupt_or_a_signal_while_copying_removes_the_copies_and_changes_nothing(self):
        def interrupt(handle):
            raise KeyboardInterrupt()
        for stop, expected in ((interrupt, KeyboardInterrupt), (lambda handle: os.kill(os.getpid(), signal.SIGTERM), SystemExit),
                               (lambda handle: os.kill(os.getpid(), signal.SIGHUP), SystemExit)):
            with self.subTest(expected):
                before = {name: signal.getsignal(name) for name in (signal.SIGTERM, signal.SIGHUP)}
                fake = FakeAdb(locales={APP: ["fr"]}, on_cat=stop)
                with self.assertRaises(expected):
                    self.read(fake)
                self.assertEqual([], fake.sets)
                self.assertEqual([], fake.shot_with)
                self.assertEqual(["fr"], fake.locales[APP])
                self.assert_no_copy_left()
                self.assertFalse(self.out.exists())
                self.assertEqual("", self.err.getvalue())
                self.assertEqual(before, {name: signal.getsignal(name) for name in before})

    def test_a_temporary_folder_that_cannot_be_removed_is_named(self):
        with patch("android_capture.remove_folder", return_value=False):
            result = self.read()
        left = result["language"]["app_languages_check"]["left_behind"]
        self.addCleanup(shutil.rmtree, left, True)
        self.assertEqual(str(self.copies[0].parent), left)
        self.assertIn(f"APKを取り出した一時フォルダを消せませんでした。中身はアプリのAPKだけです。自分で消してください: {left}", " ".join(result["notes"]))

    def test_a_temporary_folder_that_cannot_be_removed_on_an_interrupt_is_named_on_standard_error(self):
        def interrupt(handle):
            raise KeyboardInterrupt()
        fake = FakeAdb(on_cat=interrupt)
        with patch("android_capture.remove_folder", return_value=False), self.assertRaises(KeyboardInterrupt):
            self.read(fake)
        left = self.copies[0].parent
        self.addCleanup(shutil.rmtree, left, True)
        self.assertEqual([], fake.sets)
        self.assertIn(f"APKを取り出した一時フォルダを消せませんでした。中身はアプリのAPKだけです。自分で消してください: {left}", self.err.getvalue())

    def test_the_list_is_read_only_for_a_language_shot_and_never_on_a_refused_device(self):
        plain = FakeAdb()
        self.run_shot(plain, app=APP, aapt2=TOOL, out=self.root / "plain")
        self.assertNotIn(self.PM, plain.args())
        for fake, word in ((FakeAdb(props={"ro.build.version.sdk": "32"}), "Android 13"), (FakeAdb(pids="", pid_code=1), "起動していません"),
                           (FakeAdb(rows=((PHONE, "device"),)), "エミュレータだけ")):
            with self.subTest(word), self.assertRaisesRegex(ValueError, word):
                self.read(fake, **({"serial": PHONE, "allow_physical": True} if fake.rows[0][0] == PHONE else {}))
            self.assertNotIn(self.PM, fake.args())
            self.assertEqual([], fake.aapt2_calls())


class ContentTests(Folders):
    """A picture that is nearly one colour is a screen not drawn yet (the picture right after a language change is black): told in
    the result and the notes, never stopped, never deleted."""
    def go(self, picture, **kwargs):
        with patch("android_capture.time.sleep"), patch("sys.stderr", io.StringIO()):
            return self.run_shot(FakeAdb(picture=picture), app=APP, **kwargs)

    def test_a_blank_picture_after_a_language_change_says_how_long_it_waited_and_is_kept(self):
        blank = real_png(*ROOMY, shade=0)
        result = self.go(blank, language=["ja"], recreate=True)
        check = result["file"]["content_check"]
        self.assertEqual(("nearly_one_color", "#000000", 1.0), (check["state"], check["dominant_color"], check["dominant_share"]))
        note = next(note for note in result["notes"] if "ほぼ1色" in note)
        for word in ("#000000が全体の100.00%", "99%以上", "画面の作り直し中", "消さずに残してあります", "そのままで構いません", "言語を変えてから撮るまでの待ちは5秒", "--wait を長く"):
            self.assertIn(word, note)
        self.assertEqual(blank, (self.out / "01.png").read_bytes())

    def test_a_blank_picture_without_a_language_does_not_talk_about_the_wait(self):
        result = self.go(real_png(*ROOMY, shade=255))
        note = next(note for note in result["notes"] if "ほぼ1色" in note)
        self.assertIn("撮りたい画面が端末に出ているか", note)
        self.assertNotIn("--wait", note)

    def test_a_picture_that_is_not_nearly_one_colour_says_nothing(self):
        result = self.go(real_png(*ROOMY))
        self.assertEqual({"state": "varied", "threshold": device_capture.NEARLY_ONE_COLOR}, result["file"]["content_check"])
        self.assertFalse(any("ほぼ1色" in note or "判定できません" in note for note in result["notes"]))

    def test_a_picture_that_cannot_be_judged_is_kept_and_says_so(self):
        for color in (2, 6):
            with self.subTest(color):
                result = self.go(png(1080, 2400, color), out=self.root / f"hollow-{color}")
                self.assertEqual("unchecked", result["file"]["content_check"]["state"])
                self.assertTrue(any("判定できませんでした" in note for note in result["notes"]))
                self.assertTrue((self.root / f"hollow-{color}" / "01.png").is_file())

    def test_the_rgba_picture_the_emulator_gives_is_judged_too(self):
        result = self.go(real_png(*ROOMY, color=6, shade=255))
        self.assertEqual(("nearly_one_color", "#ffffff"), (result["file"]["content_check"]["state"], result["file"]["content_check"]["dominant_color"]))

    def test_a_check_that_fails_inside_never_stops_the_shot(self):
        with patch("device_capture.png_pixels.dominant_color", side_effect=RuntimeError("boom")):
            result = self.go(real_png(*ROOMY))
        self.assertEqual(("unchecked", "error"), (result["file"]["content_check"]["state"], result["file"]["content_check"]["reason"]))
        self.assertTrue((self.out / "01.png").is_file())


class PlaySizeTests(unittest.TestCase):
    def kinds(self, width, height, **kwargs):
        result = play_sizes.describe_play_size(width, height, kwargs.get("color", 2), kwargs.get("alpha", False), kwargs.get("size", 1000))
        return result["state"], [slot["kind"] for slot in result["slots"]]

    def test_the_phone_range_edges(self):
        for size, expected in (((320, 568), ("listed", ["phone"])), ((319, 568), ("not_listed", [])), ((320, 736), ("listed", ["phone"])),
                               ((320, 737), ("not_listed", [])), ((1080, 2484), ("listed", ["phone", "tablet"])), ((1080, 2485), ("not_listed", [])),
                               ((1670, 3840), ("listed", ["phone", "tablet"])), ((1669, 3841), ("not_listed", [])),
                               ((3840, 1670), ("listed", ["phone", "tablet"])), ((1670, 3841), ("listed", ["tablet"])),
                               ((3840, 3840), ("listed", ["phone", "tablet"])), ((568, 320), ("listed", ["phone"])), ((320, 320), ("listed", ["phone"]))):
            with self.subTest(size):
                self.assertEqual(expected, self.kinds(*size))

    def test_the_tablet_range_edges(self):
        for size, expected in (((1079, 1080), ("listed", ["phone"])), ((1080, 1080), ("listed", ["phone", "tablet"])),
                               ((4000, 4000), ("listed", ["tablet"])), ((7680, 7680), ("listed", ["tablet"])), ((7681, 7680), ("not_listed", [])),
                               ((7680, 7681), ("not_listed", [])), ((7680, 3340), ("listed", ["tablet"])), ((7680, 3339), ("not_listed", [])),
                               ((1080, 7680), ("not_listed", []))):
            with self.subTest(size):
                self.assertEqual(expected, self.kinds(*size))

    def test_a_size_outside_every_range_says_why_for_each_range_and_does_not_round(self):
        result = play_sizes.describe_play_size(300, 800, 2, False, 1000)
        self.assertEqual([], result["slots"])
        self.assertIn("300×800", result["message"])
        self.assertIn("320に届かない", result["message"])
        self.assertIn("2.3倍を超える", result["message"])
        self.assertIn("拡大・切り抜きもしません", result["message"])

    def test_the_message_does_not_pretend_a_pixel_size_tells_the_device_type(self):
        message = play_sizes.describe_play_size(1080, 2400, 2, False, 1000)["message"]
        self.assertIn("画素数からは決められません", message)
        self.assertIn("Wear OS", message)

    def test_the_file_form_is_a_24_bit_png_without_alpha_within_8_mb(self):
        limit = 8 * 1024 * 1024
        for color, alpha, size, ok in ((2, False, 1, True), (2, False, limit, True), (2, False, limit + 1, False), (6, True, 1, False),
                                       (4, True, 1, False), (2, True, 1, False), (0, False, 1, False), (3, False, 1, False)):
            with self.subTest((color, alpha, size)):
                form = play_sizes.describe_play_size(1080, 2400, color, alpha, size)["form"]
                self.assertIs(ok, form["ok"])
                self.assertEqual(ok, form["problems"] == [])
        self.assertIn("アルファ", play_sizes.describe_play_size(1080, 2400, 6, True, 1)["form"]["problems"][0])
        self.assertIn("8 MB", play_sizes.describe_play_size(1080, 2400, 2, False, limit + 1)["form"]["problems"][0])

    def test_data_that_cannot_be_read_or_is_not_verified_states_no_range(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rules.json"
            for text in ("", "{", "[]", '{"screenshot_rules": 5}', '{"screenshot_rules": []}'):
                path.write_text(text)
                with self.subTest(text):
                    result = play_sizes.describe_play_size(1080, 2400, 2, False, 1, path=path)
                    self.assertEqual(("unverified", []), (result["state"], result["slots"]))
                    self.assertIn("未確認", result["message"])
            self.assertEqual("unverified", play_sizes.describe_play_size(1080, 2400, 2, False, 1, path=Path(folder) / "none.json")["state"])

    def test_an_entry_that_is_unverified_dated_in_the_future_or_malformed_is_left_out(self):
        good = {"id": "A", "kind": "phone", "status": "verified", "title": "phone", "min_side": 320, "max_side": 3840, "max_ratio": 2.3,
                "verified_on": "2026-12-09"}
        today = date(2026, 12, 20)
        for change in ({"status": "unverified"}, {"verified_on": "2027-01-01"}, {"verified_on": "yesterday"}, {"min_side": "320"}, {"min_side": True},
                       {"min_side": 0}, {"min_side": 4000}, {"max_ratio": 0.5}, {"max_ratio": True}, {"max_ratio": "2.3"}, {"max_ratio": 1000}, {"id": 3},
                       {"title": None}):
            with tempfile.TemporaryDirectory() as folder, self.subTest(change):
                path = Path(folder) / "rules.json"
                path.write_text(json.dumps({"screenshot_rules": [{**good, **change}]}))
                self.assertEqual({}, play_sizes.load_rules(today, path)[0])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rules.json"
            path.write_text(json.dumps({"screenshot_rules": [good, {**good, "id": "B", "max_side": 10}]}))
            self.assertEqual("A", play_sizes.load_rules(today, path)[0]["phone"]["id"])

    def test_old_data_is_still_used_but_marked_stale(self):
        result = play_sizes.describe_play_size(1080, 2400, 2, False, 1, today=date(2027, 6, 30))
        self.assertEqual("stale", result["state"])
        self.assertIn("日数がたっています", result["message"])

    def test_the_data_file_names_its_source_and_the_day_it_was_read(self):
        entries = json.loads(play_sizes.DATA.read_text(encoding="utf-8"))["screenshot_rules"]
        self.assertEqual({"phone", "tablet", "format"}, {entry["kind"] for entry in entries})
        for entry in entries:
            self.assertEqual("verified", entry["status"])
            self.assertTrue(entry["source_url"].startswith("https://support.google.com/"))
            self.assertRegex(entry["verified_on"], r"^\d{4}-\d{2}-\d{2}$")
        rules, problem = play_sizes.load_rules(date(2026, 12, 9))
        self.assertIsNone(problem)
        self.assertEqual({"phone", "tablet", "format"}, set(rules))


class DriftTests(Folders):
    """delivery/assets.py keeps Google Play's numbers as plain constants. The same sizes have to be accepted or refused by
    both, or one of them is out of date."""
    def accepted_by_assets(self, slot, width, height, color):
        pack = self.root / f"pack-{slot}-{width}-{height}-{color}"
        manifest = pack / "07_submission" / "image-manifest.json"
        manifest.parent.mkdir(parents=True)
        path = pack / "02_images" / "screenshots" / "google-play" / slot / "frame-01.png"
        path.parent.mkdir(parents=True)
        data = png(width, height, color)
        path.write_bytes(data)
        manifest.write_text(json.dumps({"images": [{"file": str(path.relative_to(pack)), "width": width, "height": height,
                                                    "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}]}))
        images, _ = inspect_images(pack, "android", ["ja"], "ja", {})
        return any(image["slot"] == slot for image in images)

    def test_the_phone_range_is_the_same_as_the_one_in_assets(self):
        for size in ((320, 568), (319, 568), (320, 736), (320, 737), (1670, 3840), (1669, 3841), (3840, 1670), (1080, 2484), (1080, 2485),
                     (3840, 3840), (3841, 3841), (1080, 3840)):
            with self.subTest(size):
                self.assertEqual(self.accepted_by_assets("phone", *size, 2), "phone" in self.kinds(*size))

    def test_the_tablet_range_is_the_same_as_the_one_in_assets_inside_the_ratio_limit(self):
        for size in ((1080, 1080), (1079, 1080), (7680, 7680), (7681, 7680), (4000, 4000), (7680, 3340), (1080, 2400), (2000, 1100)):
            with self.subTest(size):
                for slot in ("tablet-7", "tablet-10"):
                    self.assertEqual(self.accepted_by_assets(slot, *size, 2), "tablet" in self.kinds(*size))

    def test_the_file_form_is_the_same_as_the_one_in_assets(self):
        for color, alpha in ((2, False), (6, True), (4, True), (0, False), (3, False)):
            with self.subTest(color):
                self.assertEqual(self.accepted_by_assets("phone", 1080, 2400, color),
                                 play_sizes.describe_play_size(1080, 2400, color, alpha, 1)["form"]["ok"])

    @staticmethod
    def kinds(width, height):
        return [slot["kind"] for slot in play_sizes.describe_play_size(width, height, 2, False, 1)["slots"]]


class CommandTests(Folders):
    def setUp(self):
        super().setUp()
        # The SDK's aapt2 on this Mac is never used: the app's languages are read only in the tests that give a fake one.
        aapt2 = patch("android_capture.find_aapt2", return_value=None)
        aapt2.start()
        self.addCleanup(aapt2.stop)

    def call(self, **kwargs):
        options = {"command": "device-capture", "platform": "android", "clean_status_bar": False, "language": None, "relaunch": False,
                   "recreate": False, "locale": None, "wait": None, "allow_physical": False, **kwargs}
        with database(self.workspace) as db:
            return execute(self.workspace, db, argparse.Namespace(**options))

    def counts(self):
        with database(self.workspace) as db:
            return {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}

    def under_fakes(self, fake):
        return (patch("android_capture.find_adb", return_value=Path(ADB)), patch("android_capture.subprocess.run", fake), running_server())

    def test_list_and_shot_run_through_the_command_and_save_nothing_in_storegate(self):
        before = self.counts()
        one, two, three = self.under_fakes(FakeAdb())
        with one, two, three:
            listed = self.call(device_action="list")["device_capture"]
            taken = self.call(device_action="shot", device=EMULATOR, out=str(self.out), app=APP)["device_capture"]
        self.assertEqual(1, listed["count"])
        self.assertEqual("01.png", taken["file"]["name"])
        self.assertEqual(before, self.counts())

    def test_a_phone_needs_the_flag_through_the_command_too(self):
        one, two, three = self.under_fakes(FakeAdb(rows=((PHONE, "device"),)))
        with one, two, three:
            with self.assertRaisesRegex(ValueError, "--allow-physical"):
                self.call(device_action="shot", device=PHONE, out=str(self.out), app=None)
            self.assertEqual("physical", self.call(device_action="shot", device=PHONE, out=str(self.out), app=None, allow_physical=True)["device_capture"]["device"]["kind"])

    def test_the_options_of_the_simulator_command_are_refused_for_android_before_anything_is_called(self):
        fake = FakeAdb()
        one, two, three = self.under_fakes(fake)
        with one, two, three:
            for extra in ({"language": ["ja"], "relaunch": True, "recreate": True}, {"relaunch": True}, {"locale": "ja_JP"},
                          {"require_system_language": True}, {"open_url": ["myapp://screen"]}, {"open_wait": 0}):
                with self.subTest(extra), self.assertRaisesRegex(ValueError, "Androidでは使えません"):
                    self.call(device_action="shot", device=EMULATOR, out=str(self.out), app=APP, **extra)
        self.assertEqual([], fake.calls)
        self.assertFalse(self.out.exists())

    def test_a_language_runs_through_the_command_and_saves_nothing_in_storegate(self):
        before = self.counts()
        fake = FakeAdb()
        one, two, three = self.under_fakes(fake)
        with one, two, three, patch("android_capture.time.sleep"), patch("sys.stderr", io.StringIO()):
            taken = self.call(device_action="shot", device=EMULATOR, out=str(self.out), app=APP, language=["ja"], recreate=True, wait=1)["device_capture"]
        self.assertEqual(("ja", ["ja"], [], 1, True), tuple(taken["language"][key] for key in ("requested", "applied", "original", "wait_seconds", "restored")))
        self.assertEqual([("com.example.sample", ["ja"]), ("com.example.sample", [])], fake.sets)
        self.assertEqual(before, self.counts())

    def test_several_languages_run_through_the_command_and_save_nothing_in_storegate(self):
        before = self.counts()
        fake = FakeAdb(picture_for=lambda tags: distinct_png(1 if tags == ["ja"] else 2))
        one, two, three = self.under_fakes(fake)
        with one, two, three, patch("android_capture.time.sleep"), patch("sys.stderr", io.StringIO()):
            taken = self.call(device_action="shot", device=EMULATOR, out=str(self.out), app=APP, language=["ja", "en"], recreate=True, wait=1)["device_capture"]
        self.assertEqual(["ja", "en"], [item["requested"] for item in taken["languages"]["items"]])
        self.assertEqual((1, True, []), (taken["languages"]["wait_seconds"], taken["languages"]["restored"], taken["languages"]["original"]))
        self.assertEqual([("com.example.sample", ["ja"]), ("com.example.sample", ["en"]), ("com.example.sample", [])], fake.sets)
        self.assertEqual(["en", "ja"], sorted(path.name for path in self.out.iterdir()))
        self.assertEqual(before, self.counts())

    def test_the_clean_status_bar_runs_through_the_command_alone_and_with_languages_and_saves_nothing_in_storegate(self):
        before = self.counts()
        for extra in ({}, {"language": ["ja", "en"], "recreate": True, "wait": 1}):
            with self.subTest(extra):
                fake = FakeAdb(picture_for=lambda tags: distinct_png({"ja": 1, "en": 2}.get(tags[0], 3) if tags else 3))
                one, two, three = self.under_fakes(fake)
                out = self.root / f"bar{len(extra)}"
                with one, two, three, patch("android_capture.time.sleep"), patch("sys.stderr", io.StringIO()):
                    taken = self.call(device_action="shot", device=EMULATOR, out=str(out), app=APP, clean_status_bar=True, **extra)["device_capture"]
                self.assertEqual((True, True), (taken["status_bar"]["changed"], taken["status_bar"]["restored"]))
                self.assertEqual((None, False), (fake.demo_setting, fake.in_demo))
                self.assertTrue(all(fake.demo_at_shot))
        self.assertEqual(before, self.counts())

    def test_a_language_without_recreate_or_the_app_is_refused_through_the_command_before_adb(self):
        fake = FakeAdb()
        one, two, three = self.under_fakes(fake)
        with one, two, three:
            for extra, word in (({"language": ["ja"]}, "--recreate"), ({"language": ["ja"], "recreate": True, "app": None}, "--app"),
                                ({"recreate": True}, "--language と一緒"), ({"wait": 3}, "--language と一緒")):
                with self.subTest(extra), self.assertRaisesRegex(ValueError, word):
                    self.call(device_action="shot", device=EMULATOR, out=str(self.out), **{"app": APP, **extra})
        self.assertEqual([], fake.calls)
        self.assertFalse(self.out.exists())

    def test_allow_physical_and_recreate_are_refused_for_ios_and_a_command_without_a_platform_is_ios(self):
        for extra in ({"allow_physical": True}, {"recreate": True}):
            with self.subTest(extra), self.assertRaisesRegex(ValueError, "--platform android"):
                self.call(device_action="shot", platform="ios", device="0A1B2C3D-4E5F-6789-ABCD-EF0123456789", out=str(self.out), app=None, **extra)
        for options in ({"platform": None}, {}):
            options = {"command": "device-capture", "device_action": "shot", "device": "not a udid", "out": str(self.out), "app": None, "clean_status_bar": False,
                        "language": None, "relaunch": False, "locale": None, "wait": None, **{k: v for k, v in options.items() if v is not None}}
            with database(self.workspace) as db, self.assertRaisesRegex(ValueError, "UUID"):
                execute(self.workspace, db, argparse.Namespace(**options))


# The `--out` of a command-line case: a folder that does not exist yet, in that run's own temporary folder. A shared path
# such as /tmp/x can be a file on a developer's machine, and the command would then stop at the output check, not at adb.
OUT = "<out>"


class CliTests(unittest.TestCase):
    """The real command line, with adb left alone: every case here stops before adb is called."""
    def run_cli(self, *args):
        with tempfile.TemporaryDirectory() as directory:
            env = {**os.environ, "LAUNCHTOWER_WORKSPACE_DIR": str(Path(directory) / "ws"), "ANDROID_HOME": str(Path(directory) / "none"),
                   "ANDROID_SDK_ROOT": "", "HOME": directory}
            args = [str(Path(directory) / "out") if arg == OUT else arg for arg in args]
            done = subprocess.run([sys.executable, str(Path(android_capture.__file__).with_name("launchtower.py")), "device-capture", *args],
                                  capture_output=True, encoding="utf-8", env=env, timeout=60, stdin=subprocess.DEVNULL)
        return done.returncode, done.stdout + done.stderr

    def test_the_platform_and_the_physical_flag_exist_and_a_wrong_platform_is_refused_by_the_parser(self):
        code, text = self.run_cli("shot", "--platform", "windows", "--device", EMULATOR, "--out", OUT)
        self.assertEqual(2, code)
        self.assertIn("--platform", text)
        code, text = self.run_cli("shot", "--platform", "android", "--allow-physical", "--device", "a b", "--out", OUT)
        self.assertNotEqual(2, code)
        self.assertNotIn("unrecognized", text)
        self.assertIn("--device", text)

    def test_the_simulator_options_are_refused_for_android_by_the_real_command(self):
        code, text = self.run_cli("shot", "--platform", "android", "--device", EMULATOR, "--out", OUT, "--language", "ja", "--relaunch")
        self.assertNotEqual(0, code)
        self.assertIn("Androidでは使えません", text)
        self.assertIn("--recreate を使います", text)

    def test_the_language_options_are_checked_by_the_real_command_before_adb(self):
        base = ("shot", "--platform", "android", "--device", EMULATOR, "--out", OUT)
        for extra, word in ((("--language", "ja"), "--app"), (("--language", "ja", "--app", APP), "--recreate"), (("--recreate",), "--language と一緒"),
                            (("--language", "ja", "--language", "JA", "--app", APP, "--recreate"), "重複"),
                            (("--language", "ja", "--language", "en=en_GB", "--app", APP, "--recreate"), "言語=地域"),
                            ((*sum((("--language", tag) for tag in "ja en fr de es it ko pt ru zh nl".split()), ()), "--app", APP, "--recreate"), "10個まで"),
                            (("--language", "en=en_GB", "--app", APP, "--recreate"), "言語=地域"),
                            (("--language", "ja", "--app", APP, "--recreate", "--wait", "500"), "--wait は")):
            with self.subTest(extra):
                code, text = self.run_cli(*base, *extra)
                self.assertNotEqual(0, code)
                self.assertIn(word, text)
                self.assertNotIn("adbが見つかりません", text)

    def test_recreate_is_a_flag_of_the_command_and_is_refused_for_ios(self):
        code, text = self.run_cli("shot", "--device", "0A1B2C3D-4E5F-6789-ABCD-EF0123456789", "--out", OUT, "--recreate")
        self.assertNotEqual(0, code)
        self.assertIn("--platform android", text)
        self.assertNotIn("unrecognized", text)

    def test_the_link_options_are_refused_for_android_by_the_real_command(self):
        for extra in (("--open-url", "myapp://screen"), ("--open-wait", "0")):
            with self.subTest(extra):
                code, text = self.run_cli("shot", "--platform", "android", "--device", EMULATOR, "--out", OUT, *extra)
                self.assertNotEqual(0, code)
                self.assertIn("Androidでは使えません", text)
                self.assertIn(extra[0], text)

    def test_the_clean_status_bar_is_taken_for_android_by_the_real_command(self):
        code, text = self.run_cli("shot", "--platform", "android", "--device", EMULATOR, "--out", OUT, "--clean-status-bar")
        self.assertNotEqual(0, code)
        self.assertNotIn("Androidでは使えません", text)
        self.assertIn("adbが見つかりません", text)

    def test_allow_physical_is_refused_for_ios_by_the_real_command(self):
        code, text = self.run_cli("shot", "--device", "0A1B2C3D-4E5F-6789-ABCD-EF0123456789", "--out", OUT, "--allow-physical")
        self.assertNotEqual(0, code)
        self.assertIn("--platform android", text)

    def test_without_an_sdk_the_list_says_where_it_looked_and_starts_nothing(self):
        code, text = self.run_cli("list", "--platform", "android")
        self.assertNotEqual(0, code)
        self.assertIn("adbが見つかりません", text)


if __name__ == "__main__":
    unittest.main()
