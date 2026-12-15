"""Take a screenshot from an Android emulator or phone that adb already sees, into a folder the person names (stages A1 to A6).

This is the Android side of device-capture. Stage A1 lists the connected devices and takes one PNG; it changes nothing on the
device. Stage A2 (--language with --recreate) first sets the app's own language on an emulator, takes the picture and puts the
language back. Stage A3 gives --language more than once: one picture per language, each in a folder of its own, and the
language put back once at the end (see `take_languages`). Before a language is set, stage A5 reads the languages the app's
resources have (see `read_app_languages`): the app's APK files are copied from the device into a private temporary folder on
this Mac, read with the SDK's `aapt2 dump badging`, and removed again. Stage A4 (--clean-status-bar) puts the status bar of an
emulator in SystemUI's demo mode with fixed values for the pictures and takes it out again at the end (see `tidy_status_bar`),
around the language changes when both are asked for. Stage A6 (--drop-alpha) writes, beside each picture, a copy without its
alpha channel when every pixel is opaque (see `no_alpha`); the picture itself is never changed. Nothing here boots an emulator,
starts or stops an app, installs, uninstalls, pushes, reboots or erases anything, and it never starts, stops or replaces the adb
server: a server that is not running is reported and left alone, and so is one whose version differs from the SDK's adb (an adb
client replaces such a server, which would take it from Android Studio and every other tool using it).

Every call is the SDK's own `adb` at a path found in the SDK folders (never in PATH), with an argument list, a timeout, an
environment built from scratch and no shell. A call runs only when it has exactly one of the shapes in `allowed_shape`, and a
device serial, a package name or a list of language tags is checked against a pattern first. `-s <serial>` is always given,
because adb refuses to guess among several devices. A phone (a serial that is not `emulator-<port>`) is used only when the person
says so with --allow-physical, and its language and its status bar are never changed.

The pictures go only to the folder given with --out, which is outside the Launch Tower workspace and repository and is not a store
pack. A file is never replaced. Nothing is saved in Launch Tower: the result names paths, sizes and hashes, and nothing is stored
or sent."""
import hashlib
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from assets import inspect_png
from device_capture import (catch_signals, release_signals, terminate, FILE_LIMIT, LANGUAGE_LIST_LIMIT, LANGUAGES_MAX, NEARLY_ONE_COLOR, UNCHECKED, WAIT_MAX, canonical_language,
                            check_content, check_language_folders, check_out, identical_languages, next_name)
import no_alpha
import play_sizes

HOST, PORT = "127.0.0.1", 5037
# The adb server's protocol version, as the client prints it ("Android Debug Bridge version 1.0.41") and as the server answers
# to `host:version` (hex). A client that meets a server of another version kills it and starts its own.
CLIENT_VERSION = re.compile(r"Android Debug Bridge version 1\.0\.(\d+)")
BUILD_VERSION = re.compile(r"^Version (\S{1,60})$", re.M)
# adb's serials: a USB serial, `192.168.0.5:5555`, `adb-<id>-<id>._adb-tls-connect._tcp`, `emulator-5554`. Never a leading `-`.
SERIAL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
EMULATOR = re.compile(r"emulator-([0-9]{4})")
# An emulator's console port is an even number from 5554 to 5682 and adb's is one more (Android Emulator command line page).
EMULATOR_PORTS = range(5554, 5683, 2)
PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+")
PACKAGE_MAX = 255
PROPERTIES = ("ro.build.version.sdk", "sys.boot_completed", "ro.kernel.qemu", "ro.boot.qemu")
PIDS = re.compile(r"[0-9]+(?:\s+[0-9]+)*")
# The app's own languages (stage A2). Android 13 (API 33) added them (developer.android.com/guide/topics/resources/app-languages);
# `cmd locale get-app-locales` and `set-app-locales` are read from the platform's source and were run on a real emulator on
# 2026-12-09 (docs/DEVICE-CAPTURE.md), not from a published contract. A tag is checked by shape only: the device stores a tag
# that names no real language as it is, so what it reads back is the only check.
LOCALE_API = 33
LOCALE_TAG = r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8}){0,7}"
LOCALE_TAGS_MAX = 20
LOCALE_LIST = re.compile(LOCALE_TAG + "(?:," + LOCALE_TAG + "){0,%d}" % (LOCALE_TAGS_MAX - 1))
APP_LOCALES = re.compile(r"Locales for (\S{1,255}) for user [0-9]{1,5} are \[([^\[\]]{0,1000})\]")
UNKNOWN_PACKAGE = "Unknown package"
# Seconds between setting the language and the picture. Read on a real emulator on 2026-12-09 (API 35, Settings app, a Mac with a
# load average near 2): the picture is black at once, still changing 1 second later, and the same from 2 seconds on. 5 leaves room.
WAIT_DEFAULT = 5
# The status bar's demo mode (stage A4). SystemUI's own documentation (packages/SystemUI/docs/demo_mode.md) gives the setting and
# the broadcast; its source, read on 2026-12-10, gives the rest: the broadcast is only acted on while the setting allows it (so
# `exit` has to come before the setting is put back), and the state lives in SystemUI's memory, readable only from its dump
# (DemoModeController). The values are those of Android's own demo-mode switch (DemoModeFragment), except two, for reasons given
# in docs/DEVICE-CAPTURE.md: the clock is the switch's fixed fallback 10:10 rather than the Android version as an hour, and the
# mobile signal is hidden. All of it was run on a real emulator on 2026-12-10.
DEMO_ALLOWED = "sysui_demo_allowed"
DEMO_ALLOWED_VALUES = ("null", "0", "1")
DEMO_ACTION = "com.android.systemui.demo"
DEMO_DUMP = ["shell", "dumpsys", "activity", "service", "com.android.systemui/.SystemUIService", "DemoModeController"]
DEMO_HIDDEN_ICONS = ("volume", "bluetooth", "location", "alarm", "zen", "sync", "tty", "eri", "mute", "speakerphone", "managed_profile")
DEMO_ENTER = ["-e", "command", "enter"]
DEMO_EXIT = ["-e", "command", "exit"]
DEMO_TIDY = [["-e", "command", "clock", "-e", "hhmm", "1010"],
             ["-e", "command", "network", "-e", "wifi", "show", "-e", "level", "4", "-e", "fully", "true", "-e", "mobile", "hide"],
             ["-e", "command", "battery", "-e", "level", "100", "-e", "plugged", "false"],
             ["-e", "command", "status", *[word for icon in DEMO_HIDDEN_ICONS for word in ("-e", icon, "hide")]],
             ["-e", "command", "notifications", "-e", "visible", "false"]]
DEMO_FIXED = {"clock": "10:10", "wifi_level": 4, "wifi_fully_connected": True, "mobile": "hidden", "battery_level": 100,
              "battery_plugged": False, "notification_icons": "hidden", "hidden_status_icons": list(DEMO_HIDDEN_ICONS)}
DEMO_STATE = re.compile(r"^\s*(isInDemoMode|isDemoModeAllowed)=(true|false)\s*$", re.M)
# SystemUI takes the setting and the broadcast on its own thread, so each is read back until it shows: every half second, 10 times.
DEMO_TRIES, DEMO_POLL = 10, 0.5
# Seconds after entering before the values are sent, and after them before the first picture. The first `network` sent at once
# after the first entry since boot lost its signal level on the emulator below; 1 second each side gave the values every time.
DEMO_SETTLE = 1
# The languages the app's resources have (stage A5), read on a real emulator on 2026-12-10 (docs/DEVICE-CAPTURE.md): `pm path`
# prints one `package:<path>` line per APK file (the base and each split), `stat -c %s` its size, `exec-out cat` its bytes, and
# `aapt2 dump badging` one `locales:` line per file, `'--_--'` for the resources with no language (the default ones) and a
# tag such as `'ja'`, `'es-419'` or `'sr-Latn'` for each language. A split with no resources prints `locales:` with nothing.
# A path is checked by shape before it goes into a call: the device's shell reads it.
APK_PATH = re.compile(r"(?:/[A-Za-z0-9._~=-]{1,255}){1,32}")
APK_FILES_MAX = 50
APK_BYTES_MAX = 1 << 30  # Every APK file of the app together. A bigger app is not copied, and its languages are not read.
SPACE_MARGIN = 256 << 20  # Room left free in the temporary folder on this Mac after the copies.
BUILD_TOOLS = re.compile(r"([0-9]{1,4})\.([0-9]{1,4})\.([0-9]{1,4})(?:-rc([0-9]{1,3}))?")
LOCALES_LINE = re.compile(r"^locales:(.*)$", re.M)
DEFAULT_RESOURCES = "--_--"
# Android's resources keep the old codes of four languages, and the emulator served them for the new ones: the Settings app's
# `iw` for he, `in` for id and `tl` for fil, and a test app's `ji` for yi.
OLD_CODES = {"iw": "he", "in": "id", "ji": "yi", "tl": "fil"}
NOT_READ = {
    "no_aapt2": "SDKのbuild-toolsにaapt2が見つかりません。Android StudioのSDK Managerで「Android SDK Build-Tools」を入れると読めます",
    "apk_path": "アプリのAPKの場所を読めませんでした（pm path の答えが想定と違います）",
    "too_many_files": f"アプリのAPKのファイルが{APK_FILES_MAX}個を超えるため、取り出しませんでした",
    "apk_size": "APKの大きさを読めませんでした",
    "too_large": f"アプリのAPKが合わせて{APK_BYTES_MAX >> 30} GiBを超えるため、取り出しませんでした",
    "no_space": "このMacの一時フォルダに空きが足りないため、APKを取り出しませんでした",
    "copy": "APKを端末から取り出せませんでした",
    "aapt2": "aapt2でAPKを読めませんでした",
    "adb": "adbの呼び出しが途中で失敗しました",
    "temporary": "このMacの一時フォルダにAPKを置けませんでした",
}
DEVICE_LIST_HEADER = "List of devices attached"
OPTIONS = re.compile(r"([a-z_]+):(\S+)")
NO_ADB = ("AndroidのSDKのadbが見つかりません。Android Studioなどで SDK Platform-Tools を入れ、環境変数 ANDROID_HOME か "
          "~/Library/Android/sdk に置いてください。PATHは探しません。")
NO_SERVER = ("adbサーバーが動いていません。このコマンドはadbサーバーを起動しません。Android Studioを開くか、自分で "
             "`adb start-server` を実行してから、もう一度実行してください。")


def valid_serial(value):
    return isinstance(value, str) and SERIAL.fullmatch(value) is not None


def valid_package(value):
    return isinstance(value, str) and len(value) <= PACKAGE_MAX and PACKAGE.fullmatch(value) is not None


def kind_of(serial):
    """emulator for `emulator-<port>` with a port an emulator can have, otherwise physical (a phone, a tablet, a watch)."""
    match = EMULATOR.fullmatch(serial)
    return "emulator" if match is not None and int(match.group(1)) in EMULATOR_PORTS else "physical"


def valid_locale_list(value):
    """`ja` or `en-GB,ja`: language tags of the shape Android prints, separated by commas, and nothing else."""
    return isinstance(value, str) and LOCALE_LIST.fullmatch(value) is not None


def valid_apk_path(value):
    """An absolute path to a `.apk` file made of letters, digits and `._~=-` only, with no `.` or `..` part: the forms `pm path`
    prints (`/system_ext/priv-app/SettingsGoogle/SettingsGoogle.apk`, `/data/app/~~<id>==/<package>-<id>==/base.apk`)."""
    return (isinstance(value, str) and APK_PATH.fullmatch(value) is not None and value.endswith(".apk")
            and not any(part in (".", "..") for part in value.split("/")[1:]))


def allowed_shape(args):
    """Whether `args` is exactly one of the calls this module makes. Anything else, such as `install`, `shell` with another
    command, `connect`, `kill-server` or a call without `-s`, is refused before it reaches adb."""
    if not isinstance(args, list):
        return False
    if args in (["version"], ["devices", "-l"]):
        return True
    if len(args) < 4 or args[0] != "-s" or not valid_serial(args[1]):
        return False
    rest = args[2:]
    if rest == ["exec-out", "screencap", "-p"]:
        return True
    if len(rest) == 3 and rest[:2] == ["shell", "getprop"]:
        return rest[2] in PROPERTIES
    if len(rest) == 3 and rest[:2] == ["shell", "pidof"]:
        return valid_package(rest[2])
    # Stage A5 reads the app's APK files and changes nothing: where they are, how big, and their bytes.
    if len(rest) == 4 and rest[:3] == ["shell", "pm", "path"]:
        return valid_package(rest[3])
    if len(rest) == 5 and rest[:4] == ["shell", "stat", "-c", "%s"]:
        return valid_apk_path(rest[4])
    if len(rest) == 3 and rest[:2] == ["exec-out", "cat"]:
        return valid_apk_path(rest[2])
    if rest[:4] == ["shell", "cmd", "locale", "get-app-locales"]:
        return len(rest) == 5 and valid_package(rest[4])
    if rest[:4] == ["shell", "cmd", "locale", "set-app-locales"]:
        # Without `--locales` the app's own languages are cleared (it follows the device's language again).
        if len(rest) == 5:
            return valid_package(rest[4])
        return len(rest) == 7 and valid_package(rest[4]) and rest[5] == "--locales" and valid_locale_list(rest[6])
    # The status bar's demo mode (stage A4): its one setting read, allowed, put back to 0 or deleted; SystemUI's dump of it;
    # and the broadcast with exactly the fixed extras, never others.
    if rest in (["shell", "settings", "get", "global", DEMO_ALLOWED], ["shell", "settings", "put", "global", DEMO_ALLOWED, "1"],
                ["shell", "settings", "put", "global", DEMO_ALLOWED, "0"], ["shell", "settings", "delete", "global", DEMO_ALLOWED], DEMO_DUMP):
        return True
    if rest[:5] == ["shell", "am", "broadcast", "-a", DEMO_ACTION]:
        return rest[5:] in (DEMO_ENTER, DEMO_EXIT, *DEMO_TIDY)
    return False


def trusted(path, name="adb"):
    """Why this file is not used as the SDK's tool `name` (adb or aapt2), or None when it is: it has to be a plain file of that
    name that can be run, belongs to this user or to root, and cannot be written by the group or by others."""
    try:
        resolved = path.resolve(strict=True)
        status = resolved.stat()
    except (OSError, RuntimeError):
        return "見つかりません"
    if resolved.name != name or not resolved.is_file():
        return f"{name}という名前の通常のファイルではありません"
    if not os.access(resolved, os.X_OK):
        return "実行できません"
    if status.st_uid not in (os.getuid(), 0) or stat.S_IMODE(status.st_mode) & 0o022:
        return "持ち主またはグループ・他の人の書き込み権限が安全ではありません"
    return None


def sdk_folders(environ=None, home=None):
    """The SDK folders to look in, in this order: ANDROID_HOME, ANDROID_SDK_ROOT, `~/Library/Android/sdk`."""
    environ = os.environ if environ is None else environ
    default = (Path(home) if home is not None else Path.home()) / "Library" / "Android" / "sdk"
    return [Path(environ[name]) for name in ("ANDROID_HOME", "ANDROID_SDK_ROOT") if environ.get(name)] + [default]


def find_adb(environ=None, home=None):
    """The adb of the SDK, from ANDROID_HOME, ANDROID_SDK_ROOT and `~/Library/Android/sdk`, the first that has one. PATH is
    not searched: another adb there could be a different version, which would replace the running server."""
    problems = []
    for folder in sdk_folders(environ, home):
        candidate = folder / "platform-tools" / "adb"
        why = trusted(candidate)
        if why is None:
            return candidate.resolve()
        problems.append(f"{candidate}: {why}")
    raise ValueError(NO_ADB + " 探した場所: " + " ／ ".join(problems))


def build_tools_order(name):
    """Sort key of a build-tools folder name: `36.0.0` after `36.0.0-rc1`, after `35.0.0`."""
    match = BUILD_TOOLS.fullmatch(name)
    numbers = tuple(int(part) for part in match.groups()[:3])
    return numbers + ((0, int(match.group(4))) if match.group(4) else (1, 0))


def find_aapt2(environ=None, home=None):
    """The aapt2 of the newest `build-tools/<version>` in the first SDK folder that has one (the folders `find_adb` looks in,
    in its order), with the version, or None. PATH is not searched. None is no error: the app's languages are then not read,
    and the result says so."""
    for folder in sdk_folders(environ, home):
        try:
            names = [entry.name for entry in (folder / "build-tools").iterdir() if BUILD_TOOLS.fullmatch(entry.name)]
        except OSError:
            continue
        for name in sorted(names, key=build_tools_order, reverse=True):
            candidate = folder / "build-tools" / name / "aapt2"
            if trusted(candidate, "aapt2") is None:
                return {"path": candidate.resolve(), "build_tools": name}
    return None


def clean_text(text, limit=200):
    return "".join(ch for ch in text if ch.isprintable() or ch == " ")[:limit]


def adb(adb_path, args, timeout, stdout_file=None):
    """(returncode, stdout, stderr) of one adb call. Only a call of an allowed shape runs; nothing goes through a shell. With
    `stdout_file` (a file opened for writing) the output goes straight into it and stdout comes back empty."""
    if (not allowed_shape(args) or not all(isinstance(item, str) and "\0" not in item for item in args)
            or not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0):
        raise ValueError("adbの呼び出しが許可された形ではありません。")
    home = os.environ.get("HOME") or str(Path.home())
    try:
        done = subprocess.run([str(adb_path), "-H", HOST, "-P", str(PORT), *args], timeout=timeout, stdin=subprocess.DEVNULL,
                              stdout=stdout_file if stdout_file is not None else subprocess.PIPE, stderr=subprocess.PIPE,
                              shell=False, check=False, env={"HOME": home, "PATH": "/usr/bin:/bin"})
    except FileNotFoundError:
        raise ValueError(NO_ADB) from None
    except subprocess.TimeoutExpired:
        raise ValueError(f"adb {args[2] if args[:1] == ['-s'] else args[0]} が{timeout}秒で終わりませんでした。"
                         "端末の状態を確認してください。") from None
    except OSError:
        raise ValueError(NO_ADB) from None
    return (done.returncode, (done.stdout or b"").decode("utf-8", errors="replace"),
            (done.stderr or b"").decode("utf-8", errors="replace"))


def server_version(timeout=2):
    """The adb server's protocol version, asked over its socket. This never starts a server and never talks to a device."""
    try:
        with socket.create_connection((HOST, PORT), timeout=timeout) as connection:
            connection.settimeout(timeout)
            connection.sendall(b"000chost:version")
            reader = connection.makefile("rb")
            if reader.read(4) != b"OKAY":
                raise ValueError()
            size = int(reader.read(4), 16)
            payload = reader.read(size)
            if len(payload) != size:
                raise ValueError()
            return int(payload, 16)
    except ConnectionRefusedError:
        raise ValueError(NO_SERVER) from None
    except (OSError, ValueError):
        raise ValueError("adbサーバーの版を読めませんでした。別のプログラムがポート5037を使っていないか確認してください。") from None


def check_server(adb_path):
    """Refuse unless an adb server is running and has the version of the SDK's adb. Returns what to show about adb."""
    code, out, _ = adb(adb_path, ["version"], 10)
    client = CLIENT_VERSION.search(out)
    if code or client is None:
        raise ValueError("adbの版を読めませんでした。SDKのadbを確認してください。")
    server = server_version()
    if server != int(client.group(1)):
        raise ValueError(f"動いているadbサーバー（版{server}）とSDKのadb（版{client.group(1)}）の版が違います。"
                         "このまま実行すると、adbが動いているサーバーを止めて入れ替えてしまい、Android Studioなど他のものが"
                         "切れるため、実行しませんでした。サーバーを自分で止めるか、同じ版のadbにそろえてから実行してください。")
    build = BUILD_VERSION.search(out)
    return {"path": str(adb_path), "protocol_version": server, "version": build.group(1) if build else None}


def connected_devices(adb_path):
    """The devices adb lists, from `adb devices -l`. This never starts an emulator or connects to anything."""
    code, out, _ = adb(adb_path, ["devices", "-l"], 15)
    lines = out.splitlines()
    heads = [number for number, line in enumerate(lines) if line.strip() == DEVICE_LIST_HEADER]
    if code or not heads:
        raise ValueError("adbの端末一覧を読めませんでした。adbの状態を確認してください。")
    found = []
    for line in lines[heads[0] + 1:]:
        words = line.split()
        if len(words) < 2 or not valid_serial(words[0]):
            continue
        state = "no permissions" if words[1:3] == ["no", "permissions"] else clean_text(words[1], 40)
        options = {key: clean_text(value, 60) for key, value in OPTIONS.findall(" ".join(words[2:]))}
        kind = kind_of(words[0])
        found.append({"serial": words[0], "state": state, "kind": kind, "usable": state == "device",
                      "needs_allow_physical": kind == "physical", "model": options.get("model"),
                      "product": options.get("product"), "device": options.get("device")})
    return sorted(found, key=lambda item: (item["kind"], item["serial"]))


def list_devices():
    adb_path = find_adb()
    info = check_server(adb_path)
    devices = connected_devices(adb_path)
    notes = ["adbが見ている端末だけを出します。このコマンドはエミュレータを起動せず、adbサーバーも起動しません。"]
    if not devices:
        notes.append("adbが見ている端末がありません。エミュレータを自分で起動するか、実機をUSBでつないでデバッグを許可してください。")
    if any(item["state"] != "device" for item in devices):
        notes.append("状態が `device` でない端末は撮れません（offlineは起動中か切断、unauthorizedは端末側でデバッグの許可が必要）。")
    if any(item["needs_allow_physical"] for item in devices):
        notes.append("実機は `shot` に --allow-physical を付けたときだけ撮ります。画面に通知や個人情報が写ることがあるためです。")
    return {"devices": devices, "count": len(devices), "adb": info, "notes": notes}


def read_property(adb_path, serial, name):
    code, out, _ = adb(adb_path, ["-s", serial, "shell", "getprop", name], 15)
    if code:
        raise ValueError("端末の状態を読めませんでした。端末がつながっているか確認してください。")
    return out.strip()


def runs_in_emulator(adb_path, serial):
    """What the device says about itself: an emulator sets ro.kernel.qemu (older images) or ro.boot.qemu (newer ones) to 1.
    A serial of the emulator's shape alone is no proof, since a forwarded port can carry a phone."""
    return any(read_property(adb_path, serial, name) == "1" for name in ("ro.kernel.qemu", "ro.boot.qemu"))


def app_running(adb_path, serial, package):
    """Whether the app has a process on the device, from `pidof`. The app is not started."""
    code, out, _ = adb(adb_path, ["-s", serial, "shell", "pidof", package], 15)
    if PIDS.fullmatch(out.strip()) is not None:
        return True
    if code in (0, 1) and not out.strip():
        return False
    raise ValueError("アプリが起動しているかを確かめられませんでした（この端末では pidof が使えないのかもしれません）。")


def grab(adb_path, serial, folder):
    """Take one PNG into `folder`: created when missing, and removed again when nothing ends up in it."""
    part = None
    created = not folder.exists()
    try:
        folder.mkdir(exist_ok=True)
        part = folder / f".shot-{hashlib.sha256(serial.encode()).hexdigest()[:8]}.part"
        part.unlink(missing_ok=True)
        try:
            handle = open(part, "xb")  # Never `w`: a link planted at this name must not be followed into another file.
        except OSError:
            raise ValueError("一時ファイルを新しく作れませんでした（同じ名前のファイルがあるか、書き込めません）。出力先を確認してください。") from None
        with handle:
            code, _, error = adb(adb_path, ["-s", serial, "exec-out", "screencap", "-p"], 30, stdout_file=handle)
        size = part.stat().st_size if part.is_file() else 0
        if code or not size:
            raise ValueError("画面を撮れませんでした。端末が起動していて、画面が表示されているか確認してください。"
                             + (f"（adb: {clean_text(error)}）" if error.strip() else ""))
        if size > FILE_LIMIT:
            raise ValueError("画像が大きすぎます。")
        data = part.read_bytes()
        try:
            width, height, color, alpha = inspect_png(data)
        except ValueError:
            raise ValueError("撮れたファイルがPNGとして読めませんでした。"
                             + (f"（adb: {clean_text(error)}）" if error.strip() else "")) from None
        name = next_name(folder)
        target = folder / name
        if target.exists():
            raise ValueError("同じ名前のファイルが同時にできたため、上書きせずに中止しました。もう一度実行してください。")
        part.rename(target)
        part = None
        return {"name": name, "path": str(target), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                "width": width, "height": height, "color_type": color, "alpha": alpha}
    finally:
        if part is not None:
            part.unlink(missing_ok=True)
        if created and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def refuse_ios_options(relaunch, locale, require_system_language=False, open_url=None, open_wait=None):
    """The options of the simulator command that Android does not take. Refused before anything is called."""
    given = [name for name, value in (("--relaunch", relaunch), ("--locale", locale),
                                      ("--require-system-language", require_system_language), ("--open-url", open_url),
                                      ("--open-wait", open_wait is not None)) if value]
    if not given:
        return
    hint = ""
    if "--relaunch" in given:
        hint += " --relaunch はiOSシミュレータの再起動のための指定です。Androidで言語を変えるときは --recreate を使います。"
    if "--locale" in given:
        hint += " 地域は、--language に en-GB のように地域まで含めた言語タグで渡します。"
    raise ValueError("、".join(given) + " は、Androidでは使えません。Androidで使えるのは、--language（"
                     f"{LANGUAGES_MAX}個まで）・--recreate・--wait・--clean-status-bar・--drop-alpha です。" + hint)


def check_language_options(language, recreate, wait, app):
    """The values of --language (once or several times), --recreate and --wait, before anything else. None when no language
    was asked for, otherwise the plan: the app, the languages in their canonical spelling and in the order given (`items`), and
    the seconds to wait after each is set."""
    if language is None or (isinstance(language, (list, tuple)) and not language):
        if recreate or wait is not None:
            raise ValueError("--recreate・--wait は、--language と一緒に指定してください。")
        return None
    if app is None or not recreate:
        raise ValueError("--language は、--app（言語を変えるアプリ）と --recreate（画面が作り直されてよい）の両方と一緒に指定してください。"
                         "Androidではアプリを再起動せず、端末に残るアプリ別言語の設定を変えて画面を作り直させます。撮影後に元の値へ戻しますが、"
                         "変えること自体を明示したときだけ行います。")
    asked = [language] if isinstance(language, str) else language
    if not isinstance(asked, (list, tuple)):
        raise ValueError("--language は、ja・en-US・zh-Hans のような言語の形で指定してください。")
    if any(isinstance(entry, str) and "=" in entry for entry in asked):
        raise ValueError("Androidでは、--language に「言語=地域」の形は使えません。地域まで含めた en-GB のような言語タグを指定してください。")
    tags = [canonical_language(entry) for entry in asked]
    if None in tags:
        raise ValueError("--language は、ja・en-US・zh-Hans のような言語の形で指定してください。")
    if len(tags) > LANGUAGES_MAX:
        raise ValueError(f"--language は、1回に{LANGUAGES_MAX}個までです。言語ごとに設定を変えて待つので、分けて実行してください。")
    repeated = sorted({tag for tag in tags if tags.count(tag) > 1})
    if repeated:
        raise ValueError("--language に同じ言語が重複しています（大文字小文字の違いは同じ言語として数えます）: " + "、".join(repeated))
    seconds = WAIT_DEFAULT if wait is None else wait
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not 0 <= seconds <= WAIT_MAX:
        raise ValueError(f"--wait は、0〜{WAIT_MAX}秒の整数で指定してください。")
    return {"app": app, "items": [{"language": tag} for tag in tags], "wait": seconds}


def read_app_locales(adb_path, serial, package):
    """The languages the device holds for the app: empty when the app follows the device's language. The exit code is not
    trusted: for a package the device does not have, `cmd locale` says so in its output and still exits 0."""
    code, out, _ = adb(adb_path, ["-s", serial, "shell", "cmd", "locale", "get-app-locales", package], 15)
    text = out.strip()
    if text.startswith(UNKNOWN_PACKAGE):
        raise ValueError("そのアプリは、この端末にインストールされていません。パッケージ名を確認してください。")
    match = APP_LOCALES.fullmatch(text)
    tags = None
    if not code and match is not None and match.group(1) == package:
        tags = match.group(2).split(",") if match.group(2) else []
    if tags is None or len(tags) > LOCALE_TAGS_MAX or (tags and not valid_locale_list(",".join(tags))):
        raise ValueError("アプリの言語の設定を読めませんでした（この端末の `cmd locale` が想定と違うのかもしれません）。")
    return tags


def write_app_locales(adb_path, serial, package, tags):
    """Set the languages the device holds for the app; an empty list clears them. What the device then holds is only known by
    reading it back: the call says nothing when it works."""
    args = ["-s", serial, "shell", "cmd", "locale", "set-app-locales", package]
    if tags:
        args += ["--locales", ",".join(tags)]
    code, out, _ = adb(adb_path, args, 15)
    if code or out.strip().startswith(UNKNOWN_PACKAGE):
        raise ValueError("アプリの言語を設定できませんでした。")


def same_locales(left, right):
    return [item.lower() for item in left] == [item.lower() for item in right]


class NotRead(Exception):
    """The app's languages could not be read, for the reason named (a key of NOT_READ)."""


def apk_paths(adb_path, serial, package):
    """The app's APK files on the device, the base and every split, from `pm path`."""
    code, out, _ = adb(adb_path, ["-s", serial, "shell", "pm", "path", package], 15)
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    paths = [line[len("package:"):] for line in lines if line.startswith("package:")]
    if code or not paths or len(paths) != len(lines) or not all(valid_apk_path(path) for path in paths):
        raise NotRead("apk_path")
    if len(paths) > APK_FILES_MAX:
        raise NotRead("too_many_files")
    return paths


def apk_size(adb_path, serial, path):
    code, out, _ = adb(adb_path, ["-s", serial, "shell", "stat", "-c", "%s", path], 15)
    text = out.strip()
    if code or not text.isdigit() or len(text) > 15:
        raise NotRead("apk_size")
    return int(text)


def copy_apk(adb_path, serial, path, size, target):
    """Copy one APK file from the device into `target`, a new file. Only its bytes are read; nothing on the device changes."""
    with open(target, "xb") as handle:  # Never `w`: the folder is new and private, and nothing in it is followed.
        code, _, _ = adb(adb_path, ["-s", serial, "exec-out", "cat", path], min(60 + size // (2 << 20), 600), stdout_file=handle)
    if code or target.stat().st_size != size:
        raise NotRead("copy")


def badging_locales(aapt2_path, apk, size):
    """The entries of the `locales:` line that `aapt2 dump badging` prints for one APK file, in its order."""
    try:
        done = subprocess.run([str(aapt2_path), "dump", "badging", str(apk)], timeout=min(60 + size // (4 << 20), 600),
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False, check=False,
                              env={"HOME": os.environ.get("HOME") or str(Path.home()), "PATH": "/usr/bin:/bin"})
    except (OSError, subprocess.TimeoutExpired):
        raise NotRead("aapt2") from None
    lines = LOCALES_LINE.findall((done.stdout or b"").decode("utf-8", errors="replace"))
    if done.returncode or len(lines) != 1:
        raise NotRead("aapt2")
    return re.findall(r"'([^'\n]*)'", lines[0])


def remove_folder(folder):
    """Remove the temporary folder and what is in it. Whether it is gone."""
    shutil.rmtree(folder, ignore_errors=True)
    return not folder.exists()


def read_app_languages(adb_path, serial, package):
    """The languages the app's resources have, read before anything on the device is changed (stage A5). `pm path` names the
    app's APK files, the base and every split; each is copied into a new private folder in this Mac's temporary folder
    with `exec-out cat` and read with the SDK's `aapt2 dump badging`, and the folder is removed before this returns, on Ctrl+C
    and on a terminate or hang-up signal too. Nothing on the device is changed, and nothing is left in the output folder.

    The answer is a check, never an error: `{"state": "read", "locales": [...], "default_resources": ..., "apk_files": [...],
    ...}` or `{"state": "unchecked", "reason": ..., "message": ...}` when aapt2 is missing or a step fails. The list is what
    the resources hold, libraries' included, and a split that is not on the device is not in it."""
    tool = find_aapt2()
    if tool is None:
        return {"state": "unchecked", "reason": "no_aapt2", "message": NOT_READ["no_aapt2"]}
    folder, saved, answer = None, catch_signals(), None
    try:
        paths = apk_paths(adb_path, serial, package)
        sizes = [apk_size(adb_path, serial, path) for path in paths]
        if sum(sizes) > APK_BYTES_MAX:
            raise NotRead("too_large")
        folder = Path(tempfile.mkdtemp(prefix="storegate-apk-"))
        if shutil.disk_usage(folder).free < sum(sizes) + SPACE_MARGIN:
            raise NotRead("no_space")
        found, default, skipped = {}, False, 0
        for number, (path, size) in enumerate(zip(paths, sizes)):
            target = folder / f"{number:02d}.apk"
            copy_apk(adb_path, serial, path, size, target)
            for entry in badging_locales(tool["path"], target, size):
                if entry == DEFAULT_RESOURCES:
                    default = True
                elif re.fullmatch(LOCALE_TAG, entry):
                    found.setdefault(entry.lower(), entry)
                else:
                    skipped += 1
            target.unlink()
        answer = {"state": "read", "locales": sorted(found.values(), key=str.lower), "default_resources": default,
                  "apk_files": [path.rsplit("/", 1)[1] for path in paths], "aapt2": str(tool["path"]), "build_tools": tool["build_tools"]}
        if skipped:
            answer["unread_entries"] = skipped
    except NotRead as error:
        answer = {"state": "unchecked", "reason": error.args[0], "message": NOT_READ[error.args[0]]}
    except ValueError:
        answer = {"state": "unchecked", "reason": "adb", "message": NOT_READ["adb"]}
    except OSError:
        answer = {"state": "unchecked", "reason": "temporary", "message": NOT_READ["temporary"]}
    finally:
        try:
            if folder is not None and not remove_folder(folder):
                if answer is not None:
                    answer["left_behind"] = str(folder)
                else:
                    print(f"[device-capture] APKを取り出した一時フォルダを消せませんでした。中身はアプリのAPKだけです。自分で消してください: {folder}",
                          file=sys.stderr, flush=True)
        finally:
            release_signals(saved)
    return answer


def language_key(tag):
    """A tag in lowercase with Android's old language codes read as the new ones (`iw-IL` is `he-il`)."""
    parts = tag.lower().split("-")
    return "-".join([OLD_CODES.get(parts[0], parts[0]), *parts[1:]])


def match_app_language(language, locales):
    """How the app's language list covers `language`: `listed` with the entry when the list has the tag itself (case and the
    old codes aside), `other_variant` with the entries of the same language when it has that language only with another
    region or script, or with none, and `not_listed` when it has nothing of the language. Which entry Android then uses is
    not decided here: on the emulator `es` and `es-MX` used `es-419` and `zh-HK` used `zh-TW`, while `zh-CN` did not use
    `zh-TW` and the Settings app's `en-US` used its default resources although it has `en-GB` (docs/DEVICE-CAPTURE.md)."""
    key = language_key(language)
    for entry in locales:
        if language_key(entry) == key:
            return {"app_language": "listed", "matched_locale": entry}
    same = [entry for entry in locales if language_key(entry).split("-")[0] == key.split("-")[0]]
    if same:
        return {"app_language": "other_variant", "matched_locale": None, "same_language": same}
    return {"app_language": "not_listed", "matched_locale": None}


def app_language_fields(shipped, language):
    """What the result says about one requested language against the app's list."""
    if shipped["state"] != "read":
        return {"app_language": "unchecked", "matched_locale": None}
    return match_app_language(language, shipped["locales"])


def shown_list(tags):
    return "、".join(tags[:LANGUAGE_LIST_LIMIT]) + ("…" if len(tags) > LANGUAGE_LIST_LIMIT else "") if tags else "なし"


def app_language_notes(plan, shipped):
    """What the person has to know about the app's own languages: whether they were read, and the requested languages the
    list does not have. A language the list does not have is shot all the same, with a note (docs/DEVICE-CAPTURE.md says why)."""
    left = ([f"APKを取り出した一時フォルダを消せませんでした。中身はアプリのAPKだけです。自分で消してください: {shipped['left_behind']}"]
            if shipped.get("left_behind") else [])
    if shipped["state"] != "read":
        return [f"アプリが持つ言語は確認できませんでした（{shipped['message']}）。持っていない言語を指定しても端末は何も言わず、"
                "アプリの既定の言語のまま表示されます。撮った画像で確かめてください。", *left]
    fields = {item["language"]: app_language_fields(shipped, item["language"]) for item in plan["items"]}
    missing = [language for language, field in fields.items() if field["app_language"] == "not_listed"]
    variants = {language: field["same_language"] for language, field in fields.items() if field["app_language"] == "other_variant"}
    notes = []
    if not shipped["locales"]:
        notes.append("このアプリの資源には言語の指定のない既定の資源しかなく（一覧: なし）、"
                     f"{'、'.join(f'「{language}」' for language in missing)} も既定の資源で表示されます。撮るのは止めていません。"
                     "撮った画像で確かめてください。")
    elif missing:
        notes.append(f"{'、'.join(f'「{language}」' for language in missing)} は、アプリが持つ言語の一覧（APKの資源にある言語）にありません。"
                     "端末は何も言わず、アプリの既定の資源（言語の指定のない資源）で表示します。既定の資源が何語かは一覧から分からないため"
                     "（たとえばAndroidの設定アプリは、既定の資源が英語で、一覧に en がありません）、撮るのは止めていません。撮った画像で確かめてください。"
                     f"一覧: {shown_list(shipped['locales'])}")
    if variants:
        notes.append("、".join(f"「{language}」（一覧にあるのは {shown_list(same)}）" for language, same in variants.items())
                     + " は、アプリが持つ言語の一覧に、同じ言語の別の地域や字体の分だけがあります。エミュレータでは、地域だけが違うときはそれが使われ"
                     "（es と es-MX に es-419、zh-HK に zh-TW）、字体が違うとき（zh-CN に zh-TW はなし）や米国の英語（en-US）では既定の資源で表示されました。"
                     "撮った画像で確かめてください。")
    if not missing and not variants:
        notes.append("指定した言語は、どれもアプリが持つ言語の一覧（APKの資源にある言語）にありました。")
    notes.append("この一覧は、アプリのAPKの資源にある言語です。ライブラリの資源も入るため、アプリ自身の文字が翻訳されている証明ではありません。")
    if len(shipped["apk_files"]) > 1:
        notes.append(f"このアプリは、{len(shipped['apk_files'])}個のAPK（ベースと分割APK）で入っているため、すべてを読みました。"
                     "端末に入っていない分割APKの言語は一覧に出ず、アプリがその言語を持っていても既定の言語で表示されます。")
    if shipped.get("unread_entries"):
        notes.append(f"aapt2の一覧に、言語の形として読めない項目が{shipped['unread_entries']}個あり、数えていません。")
    return notes + left


def show_locales(tags):
    return "、".join(tags) if tags else "なし（端末の言語に従う）"


def quoted(text):
    return text if re.fullmatch(r"[A-Za-z0-9_@%+=:,./-]+", text) else "'" + text.replace("'", "'\\''") + "'"


def restore_command(adb_path, serial, package, tags):
    """The command that puts the app's languages back by hand."""
    words = [quoted(str(adb_path)), "-s", serial, "shell", "cmd", "locale", "set-app-locales", package]
    return " ".join(words + (["--locales", ",".join(tags)] if tags else []))


def put_back(adb_path, serial, package, original, state):
    """Put the app's languages back to what they were and read them again to be sure. Says how to do it by hand when that fails."""
    if not state["changed"]:
        return
    try:
        write_app_locales(adb_path, serial, package, original)
        state["restored"] = same_locales(read_app_locales(adb_path, serial, package), original)
    except ValueError:
        state["restored"] = False
    if not state["restored"]:
        state["restore_command"] = restore_command(adb_path, serial, package, original)


def take_languages(adb_path, serial, folder, plan, original, taken):
    """One picture of the app in each language asked for. Each language is set, read back, waited on and shot in turn, and the
    app's languages are put back to `original` once at the end, whether it worked or not (an interrupt and a terminate signal
    included). One language goes into `folder` itself; several go into a folder each under it. What is taken is added to `taken`
    as it goes and is never deleted, so a failure part way still says what was kept. The way to put the languages back by hand
    is printed before anything is changed, for a stop that cannot be caught. A failure says in the same message what could not
    be put back and how to."""
    package, items = plan["app"], plan["items"]
    many = len(items) > 1
    command = restore_command(adb_path, serial, package, original)
    state = {"changed": False, "restored": None, "applied": {}}
    saved = catch_signals()
    made = many and not folder.exists()
    try:
        try:
            if many:
                try:
                    folder.mkdir(exist_ok=True)
                except OSError:
                    raise ValueError("出力先のフォルダを作れませんでした。書き込めるか確認してください。") from None
            print(f"[device-capture] アプリ「{package}」の言語を一時的に変えます。変える前の値: {show_locales(original)}。"
                  f"途中で強制終了したときは、次で元に戻せます: {command}", file=sys.stderr, flush=True)
            for item in items:
                language = item["language"]
                try:
                    state["changed"] = True  # From here a restore is owed: the language may be set even when the call then fails.
                    write_app_locales(adb_path, serial, package, [language])
                    applied = read_app_locales(adb_path, serial, package)
                    if not same_locales(applied, [language]):
                        raise ValueError(f"アプリの言語を「{language}」に設定しましたが、読み戻すと「{show_locales(applied)}」でした。"
                                         "端末が設定を受け付けなかったため、撮らずに中止しました。")
                    time.sleep(plan["wait"])
                    if not app_running(adb_path, serial, package):
                        raise ValueError("言語を変えた後、アプリが起動した状態ではなくなりました（落ちた可能性があります）。")
                    file = grab(adb_path, serial, folder / language if many else folder)
                except ValueError as error:
                    if many:
                        raise ValueError(f"言語「{language}」の撮影で止まりました。{error}") from None
                    raise
                state["applied"][language] = applied
                taken.append({"language": language, **file} if many else file)
        except BaseException as error:
            put_back(adb_path, serial, package, original, state)
            kept = "、".join(file["path"] for file in taken)
            if taken and not isinstance(error, ValueError):
                print(f"[device-capture] 中断しました。ここまでに撮れた画像は、削除せずに残してあります: {kept}", file=sys.stderr, flush=True)
            if isinstance(error, ValueError):
                notes = []
                if taken:
                    notes.append(f"ここまでに撮れた画像は、削除せずに残してあります: {kept}。")
                if state.get("restore_command"):
                    notes.append("さらに、アプリの言語を元に戻せませんでした。次を実行して戻してください: " + state["restore_command"])
                if notes:
                    raise ValueError(f"{error} " + " ".join(notes)) from None
            raise
        put_back(adb_path, serial, package, original, state)
        return state
    finally:
        release_signals(saved)
        if made and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def read_demo_allowed(adb_path, serial):
    """The value of `sysui_demo_allowed`: None when it was never set (the device prints `null`), "0" or "1". Any other value
    stops the run before anything is changed: putting it back is only sure for these three."""
    code, out, _ = adb(adb_path, ["-s", serial, "shell", "settings", "get", "global", DEMO_ALLOWED], 15)
    value = out.strip()
    if code or value not in DEMO_ALLOWED_VALUES:
        raise ValueError(f"ステータスバーのデモモードの設定（{DEMO_ALLOWED}）を読めなかったか、想定外の値でした。"
                         "元の値へ確実に戻せないため、変更せずに中止しました。")
    return None if value == "null" else value


def write_demo_allowed(adb_path, serial, value):
    """Allow the demo mode ("1"), or put the setting back: "0", or deleted when it was never set. What the device then holds is
    only known by reading it back."""
    tail = ["delete", "global", DEMO_ALLOWED] if value is None else ["put", "global", DEMO_ALLOWED, value]
    code, _, _ = adb(adb_path, ["-s", serial, "shell", "settings", *tail], 15)
    if code:
        raise ValueError(f"ステータスバーのデモモードの設定（{DEMO_ALLOWED}）を変えられませんでした。")


def read_demo_state(adb_path, serial):
    """(in the demo mode, the demo mode allowed), as SystemUI says in its own dump. The state is kept in SystemUI's memory, not
    in a setting, so this is the only place that tells. A dump without exactly one of each line is not guessed at."""
    code, out, _ = adb(adb_path, ["-s", serial, *DEMO_DUMP], 15)
    found = DEMO_STATE.findall(out)
    names = [name for name, _ in found]
    if code or sorted(names) != ["isDemoModeAllowed", "isInDemoMode"]:
        raise ValueError("ステータスバーのデモモードの状態を読めませんでした（この端末のSystemUIが想定と違うのかもしれません）。")
    values = dict(found)
    return values["isInDemoMode"] == "true", values["isDemoModeAllowed"] == "true"


def wait_demo_state(adb_path, serial, wanted):
    """Whether SystemUI comes to the state `wanted` (a function of `read_demo_state`) within DEMO_TRIES reads."""
    for attempt in range(DEMO_TRIES):
        if wanted(*read_demo_state(adb_path, serial)):
            return True
        if attempt + 1 < DEMO_TRIES:
            time.sleep(DEMO_POLL)
    return False


def demo_broadcast(adb_path, serial, extras):
    """Send one demo-mode broadcast. It says it was sent, not that SystemUI acted on it: entering and leaving are read back from
    the dump, and the values are seen only in the picture."""
    code, out, _ = adb(adb_path, ["-s", serial, "shell", "am", "broadcast", "-a", DEMO_ACTION, *extras], 15)
    if code or "Broadcast completed" not in out:
        raise ValueError("ステータスバーのデモモードへの指示を送れませんでした。")


def show_allowed(value):
    return "未設定" if value is None else value


def bar_restore_command(adb_path, serial, original):
    """The commands that take the status bar out of the demo mode and put the setting back by hand, in the order that works from
    any point: the broadcast is only acted on while the setting allows it, so it is allowed first and put back last."""
    head = f"{quoted(str(adb_path))} -s {serial} shell"
    words = [f"{head} settings put global {DEMO_ALLOWED} 1", f"{head} am broadcast -a {DEMO_ACTION} {' '.join(DEMO_EXIT)}"]
    if original is None:
        words.append(f"{head} settings delete global {DEMO_ALLOWED}")
    elif original == "0":
        words.append(f"{head} settings put global {DEMO_ALLOWED} 0")
    return " && ".join(words)


def tidy_status_bar(adb_path, serial, bar):
    """Put the status bar in the demo mode with the fixed values, unless it already is in it: someone else's demo mode would be
    ended by ours, so that stops the run before anything is changed. `bar` says from which point a restore is owed."""
    original = read_demo_allowed(adb_path, serial)
    try:
        in_demo, _ = read_demo_state(adb_path, serial)
    except ValueError as error:
        # Seen on an emulator: for about a minute after sys.boot_completed, SystemUI's dump answers only with a timeout.
        raise ValueError(f"{error}端末を起動した直後は、SystemUIがまだ応えないことがあります。1分ほど待ってからやり直してください。"
                         "端末の設定や表示は何も変えていません。") from None
    if in_demo:
        raise ValueError("この端末のステータスバーは、既にデモモードになっています。終わらせると元の表示に戻せないため、"
                         "変更せずに中止しました。`--clean-status-bar` なしで撮るか、自分でデモモードを終えてから実行してください。")
    bar["original"] = {DEMO_ALLOWED: original, "in_demo_mode": False}
    print(f"[device-capture] ステータスバーを一時的にデモモードで固定します。変える前の {DEMO_ALLOWED}: {show_allowed(original)}。"
          f"途中で強制終了したときは、次で元に戻せます: {bar_restore_command(adb_path, serial, original)}", file=sys.stderr, flush=True)
    bar["changed"] = True  # From here a restore is owed, even when a call below fails part way.
    if original != "1":
        write_demo_allowed(adb_path, serial, "1")
        if not wait_demo_state(adb_path, serial, lambda in_demo, allowed: allowed):
            raise ValueError("ステータスバーのデモモードを許可しましたが、SystemUIが受け取りませんでした。撮らずに中止しました。")
    demo_broadcast(adb_path, serial, DEMO_ENTER)
    if not wait_demo_state(adb_path, serial, lambda in_demo, allowed: in_demo):
        raise ValueError("ステータスバーのデモモードに入れませんでした（SystemUIが指示を受け付けませんでした）。撮らずに中止しました。")
    time.sleep(DEMO_SETTLE)
    for extras in DEMO_TIDY:
        demo_broadcast(adb_path, serial, extras)
    time.sleep(DEMO_SETTLE)


def restore_status_bar(adb_path, serial, bar):
    """Take the status bar out of the demo mode, and only once SystemUI says it is out, put the setting back: put back first,
    the broadcast that ends the demo mode would be ignored and the bar would stay fixed until SystemUI restarts. Read back both.
    Says how to do it by hand when that fails."""
    if not bar["changed"]:
        return
    original = bar["original"][DEMO_ALLOWED]
    try:
        demo_broadcast(adb_path, serial, DEMO_EXIT)
        if not wait_demo_state(adb_path, serial, lambda in_demo, allowed: not in_demo):
            raise ValueError()
        if original != "1":
            write_demo_allowed(adb_path, serial, original)
        bar["restored"] = read_demo_allowed(adb_path, serial) == original
    except ValueError:
        bar["restored"] = False
    if not bar["restored"]:
        bar["restore_command"] = bar_restore_command(adb_path, serial, original)


def take(adb_path, serial, folder, plan, original, tidy):
    """The pictures: one, or one per language. With `tidy` the status bar is put in the demo mode once before anything else and
    taken out once after everything else, the app's languages being put back first, whether it worked or not (an interrupt and a
    terminate signal included). Returns the files, the languages' story and the status bar's."""
    bar = {"requested": True, "changed": False, "restored": None} if tidy else None
    files, state = [], None
    saved = catch_signals() if tidy else {}
    try:
        try:
            if tidy:
                tidy_status_bar(adb_path, serial, bar)
            if plan is None:
                files.append(grab(adb_path, serial, folder))
            else:
                state = take_languages(adb_path, serial, folder, plan, original, files)
        except BaseException as error:
            if bar is not None:
                restore_status_bar(adb_path, serial, bar)
                owed = bar.get("restore_command")
                if owed and isinstance(error, ValueError):
                    raise ValueError(f"{error} さらに、ステータスバーを元に戻せませんでした。次を実行して戻してください: {owed}") from None
                if owed:
                    print(f"[device-capture] ステータスバーを元に戻せませんでした。次を実行して戻してください: {owed}", file=sys.stderr, flush=True)
            raise
        if bar is not None:
            restore_status_bar(adb_path, serial, bar)
        return files, state, bar
    finally:
        release_signals(saved)


def bar_notes(bar):
    """What the person has to know about a status bar put in the demo mode."""
    fixed = ("時刻10:10、Wi-Fiの電波4本（接続済み）、モバイル回線の表示なし、電池100%（充電なし）、通知アイコンなし、"
             "音量・Bluetooth・位置情報・アラームなどのアイコンなし")
    original = show_allowed(bar["original"][DEMO_ALLOWED])
    if bar["restored"]:
        notes = [f"ステータスバーを撮影の間だけデモモードで固定しました（{fixed}）。撮影後にデモモードを終え、{DEMO_ALLOWED} を"
                 f"元の値（{original}）に戻して、読み戻して確かめました。"]
    else:
        notes = [f"ステータスバーを撮影の間だけデモモードで固定しました（{fixed}）。撮影後に元へ戻せませんでした。"
                 "次を実行して戻してください: " + bar["restore_command"]]
    notes.append("固定したのはステータスバーの表示だけです。通知そのもの（画面の上に出る通知や通知のパネル）、ナビゲーションバー、"
                 "アプリの画面の中身は変えていません。デモモードは指示を受け付けたかしか返さないため、固定した値が表示されたかは"
                 "読み戻していません。撮った画像で確かめてください。")
    return notes


def language_notes(plan, original, state, shipped, tidy=False):
    """What the person has to know about a language shot: what was changed on the device, what was put back, what was not checked."""
    languages = [item["language"] for item in plan["items"]]
    names = "、".join(f"「{language}」" for language in languages)
    recreated = ("設定を変えると画面（Activity）が作り直されます。作り直した後に今の画面が残るかどうかはアプリによるため、"
                 "撮った画像で確かめてください。")
    if len(languages) == 1:
        notes = [f"アプリの言語を「{languages[0]}」にしてから撮りました。端末に残るアプリ別言語の設定を一時的に変えたもので、アプリは再起動していません。"
                 + recreated]
        if state["restored"]:
            notes.append(f"撮影後、アプリの言語を元の値（{show_locales(original)}）に戻して、読み戻して確かめました。"
                         "このとき画面がもう一度作り直されます。")
        if same_locales(original, languages):
            notes.append("このアプリは、撮る前からその言語に設定されていました。")
    else:
        notes = [f"アプリの言語を{names}の順に、1つずつ設定して撮りました。端末に残るアプリ別言語の設定を一時的に変えたもので、アプリは再起動していません。"
                 "設定を変えるたびに画面（Activity）が作り直されます。作り直した後に今の画面が残るかどうかはアプリによるため、"
                 "撮った画像で確かめてください。画像は、言語ごとのフォルダに入れました。"]
        if state["restored"]:
            notes.append(f"全部撮り終えた後、アプリの言語を元の値（{show_locales(original)}）に1回だけ戻して、読み戻して確かめました。"
                         "このとき画面がもう一度作り直されます。")
        already = [language for language in languages if same_locales(original, [language])]
        if already:
            notes.append("、".join(f"「{language}」" for language in already) + " は、撮る前からその言語に設定されていました。")
    if not state["restored"]:
        notes.append("アプリの言語を元に戻せませんでした。次を実行して戻してください: " + state["restore_command"])
    notes.extend(app_language_notes(plan, shipped))
    notes.append("端末全体の言語は変えていません。キーボードや権限のダイアログなど、アプリの外の表示は端末の言語のままです。"
                 + ("" if tidy else "ステータスバー（時刻・電波・電池）や通知も、変えていないので写ったままです。"))
    return notes


def identical_notes(files):
    """A note when pictures of different languages are the same file, byte for byte. A language the app does not have is shown
    in its default one, so such a pair is the way to notice it; a pair that differs proves nothing, because the clock in the
    status bar changes the file."""
    identical = identical_languages(files) if len(files) > 1 else []
    if not identical:
        return [], []
    return identical, ["言語が違うのに、同じ画像になったものがあります: "
                       + " / ".join("、".join(f"「{language}」" for language in group) for group in identical)
                       + "。アプリがその言語を持っていないと、端末は何も言わずアプリの既定の言語で表示するため、同じ画像になります。"
                       "文字のない画面を撮ったときも、同じ画像になることがあります。"]


def form_notes(files, sizes):
    """What Google Play would refuse in the files. A problem every picture has is said once; one that only some pictures have
    names their languages."""
    found = {}
    for file, size in zip(files, sizes):
        for problem in size["form"]["problems"]:
            found.setdefault(problem, []).append(file.get("language"))
    return [("「" + "」「".join(languages) + "」の画像: " if len(files) > 1 and len(languages) < len(files) else "") + problem
            for problem, languages in found.items()]


def no_alpha_notes(files, asked):
    """What the person has to know about the copies without the alpha channel (--drop-alpha), or how to ask for them when a
    picture has an alpha channel and they were not asked for."""
    many = len(files) > 1
    if not asked:
        if any(file["alpha"] for file in files):
            return ["--drop-alpha を付けると、全画素が不透明な画像に限って、Google Playが受け付ける24ビットPNGの別ファイル（01-no-alpha.png の形の名前）を"
                    "同じフォルダに作ります。元の画像は変えません。"]
        return []
    made = [file for file in files if file["no_alpha"]["state"] == "made"]
    others = [file for file in files if file["no_alpha"]["state"] != "made"]
    notes = []
    if made:
        paths = "、".join((f"「{file['language']}」{file['no_alpha']['path']}" if many else file["no_alpha"]["path"]) for file in made)
        notes.append(f"アルファチャンネルを外した別ファイルを作りました: {paths}。全画素が不透明だったので、背景の色は足していません。"
                     "作った後に読み戻して、寸法が同じこと・アルファなしの24ビットPNGであること・全画素の赤・緑・青が元の画像と同じことを確かめました。"
                     "元の画像は、そのまま残してあります。Google Playには、この別ファイルを使えます。")
    for file in others:
        label = f"「{file['language']}」の画像: " if many else ""
        if file["no_alpha"]["state"] == "not_needed":
            notes.append(label + file["no_alpha"]["reason"])
        else:
            notes.append(f"{label}アルファチャンネルを外した別ファイルは作りませんでした。{file['no_alpha']['reason']}"
                         "元の画像は、そのまま残してあります。")
    return notes


def content_notes(files, plan):
    """What the person has to know about pictures that look like a screen not drawn yet, or that could not be judged. Nothing
    is said about a picture that is `varied`: that check cannot tell a real screen from one that only looks like one."""
    many = len(files) > 1
    blank, unchecked = [], []
    for file in files:
        check, label = file["content_check"], (f"「{file['language']}」" if many else "")
        if check["state"] == "nearly_one_color":
            share = f"{check['dominant_share'] * 100:.2f}%"
            blank.append(f"{label}（{check['dominant_color']}が{share}）" if many else f"{check['dominant_color']}が全体の{share}")
        elif check["state"] == "unchecked":
            unchecked.append(f"{label}（{check['message']}）" if many else check["message"])
    notes = []
    if blank:
        threshold = f"同じ1色が全体の{NEARLY_ONE_COLOR * 100:g}%以上"
        found = (f"次の言語の画像が、ほぼ1色（{threshold}）でした: {'、'.join(blank)}。" if many
                 else f"撮れた画像は、ほぼ1色（{threshold}）でした（{blank[0]}）。")
        if plan is not None:
            each = "言語ごとに、" if many else ""
            advice = (f"{each}言語を変えてから撮るまでの待ちは{plan['wait']}秒でした。--wait を長くして撮り直すと、"
                      "画面が出てから撮れることがあります。")
        else:
            advice = "撮りたい画面が端末に出ているか確認してください。"
        notes.append(found + "画面の作り直し中や、画面が出る前の画像を撮った可能性があります。画像は消さずに残してあります。"
                     "本当にその色の画面なら、そのままで構いません。" + advice)
    if unchecked:
        head = ("判定できなかった画像があります: " + "、".join(unchecked) if many
                else "撮れた画像は、ほぼ1色かどうかを判定できませんでした。" + unchecked[0])
        notes.append(head + " 画像を見て、撮りたい画面になっているか確認してください。")
    return notes


def shot(serial, out, app, workspace, root, allow_physical=False, language=None, recreate=False, wait=None, clean_status_bar=False,
         drop_alpha=False):
    """The whole command for one shot, or for one shot per language. Nothing is changed on the device unless a language or a
    clean status bar was asked for and every check before it passed, and nothing is written unless the checks pass. With
    `drop_alpha`, a copy without the alpha channel is written beside each picture once the device is done with (its language and
    its status bar put back): a file of its own, and only when every pixel is opaque."""
    if not valid_serial(serial):
        raise ValueError("--device は、`device-capture list --platform android` に出た端末のシリアルを指定してください。")
    if app is not None and not valid_package(app):
        raise ValueError("--app は、パッケージ名の形（com.example.app のように、ピリオドでつないだ英数字とアンダースコア）にしてください。")
    plan = check_language_options(language, recreate, wait, app)
    folder = check_out(out, workspace, root)
    languages = [item["language"] for item in plan["items"]] if plan is not None else []
    if len(languages) > 1:
        check_language_folders(folder, languages, workspace, root)
    adb_path = find_adb()
    info = check_server(adb_path)
    device = next((item for item in connected_devices(adb_path) if item["serial"] == serial), None)
    if device is None:
        raise ValueError("その端末はadbにつながっていません。このコマンドはエミュレータを起動せず、端末にもつながりません。"
                         "`device-capture list --platform android` で確認し、エミュレータを自分で起動してください。")
    if device["state"] != "device":
        raise ValueError(f"その端末の状態は「{device['state']}」で、撮れる状態ではありません。"
                         "起動が終わるのを待つか、実機は端末側でデバッグを許可してください。")
    if device["kind"] == "emulator" and not runs_in_emulator(adb_path, serial):
        # Read before anything is changed: a device that does not say it is an emulator is treated as a phone.
        device = {**device, "kind": "physical", "needs_allow_physical": True}
    if plan is not None and device["kind"] != "emulator":
        raise ValueError("言語を変えて撮れるのは、エミュレータだけです。実機のアプリ別言語は、--allow-physical を付けても変えません。"
                         "言語を変えずに撮るときは --language と --recreate を外してください。")
    if clean_status_bar and device["kind"] != "emulator":
        raise ValueError("ステータスバーを整えて撮れるのは、エミュレータだけです。実機のステータスバーは、--allow-physical を付けても変えません。"
                         "整えずに撮るときは --clean-status-bar を外してください。")
    if device["needs_allow_physical"] and not allow_physical:
        raise ValueError("その端末は実機（エミュレータではない端末）です。画面に通知や個人情報が写ることがあるため、"
                         "実機を撮るときだけ --allow-physical を付けてください。")
    if read_property(adb_path, serial, "sys.boot_completed") != "1":
        raise ValueError("その端末は、まだ起動が終わっていません。ホーム画面が出てから、もう一度実行してください。")
    level = read_property(adb_path, serial, "ro.build.version.sdk")
    api = int(level) if level.isdigit() else None
    if plan is not None and (api is None or api < LOCALE_API):
        raise ValueError("アプリ別の言語はAndroid 13（APIレベル33）以降の機能です。この端末のAPIレベルは"
                         + (f"{api}です。" if api is not None else "読めませんでした。") + "言語を変えずに撮るときは --language と --recreate を外してください。")
    notes = []
    if app is not None:
        if not app_running(adb_path, serial, app):
            raise ValueError("そのアプリは、この端末で起動していません。このコマンドはアプリを起動しません。"
                             "自分で起動し、撮る画面まで進めてから実行してください。")
    else:
        notes.append("--app がないため、アプリが起動しているかは確認していません。")
    shipped = read_app_languages(adb_path, serial, app) if plan is not None else None
    original = read_app_locales(adb_path, serial, app) if plan is not None else None
    files, state, bar = take(adb_path, serial, folder, plan, original, clean_status_bar)
    for file in files:
        file["content_check"] = check_content(file["path"])
        if drop_alpha:
            file["no_alpha"] = no_alpha.copy_without_alpha(file["path"], file["sha256"])
            if file["no_alpha"]["state"] == "made":
                copy = file["no_alpha"]
                copy["form"] = play_sizes.describe_play_size(copy["width"], copy["height"], copy["color_type"], copy["alpha"], copy["bytes"])["form"]
    sizes = [play_sizes.describe_play_size(file["width"], file["height"], file["color_type"], file["alpha"], file["bytes"]) for file in files]
    size = sizes[0]
    if bar is not None:
        notes.extend(bar_notes(bar))
    if plan is None and bar is None:
        notes.append("端末の設定や表示は変えていません。ステータスバー（時刻・電波・電池）や通知は、写ったままです。")
    elif plan is not None:
        notes.extend(language_notes(plan, original, state, shipped, tidy=bar is not None))
    identical, same_notes = identical_notes(files)
    notes.extend(same_notes)
    if len({(file["width"], file["height"]) for file in files}) > 1:
        notes.append("画像の寸法が言語ごとに違います。撮影の途中で端末の向きや画面を変えていないか確認してください。寸法の判定は、最初の画像のものです。")
    notes.extend(form_notes(files, sizes))
    notes.extend(no_alpha_notes(files, drop_alpha))
    notes.extend(content_notes(files, plan))
    if device["kind"] == "physical":
        notes.append("実機の画面を撮りました。通知やアカウント名など、個人情報が写っていないか、画像を開いて確かめてください。")
    notes.append("撮った画像は素材パックには入れていません。確認してから自分でパックへ入れてください。")
    single = len(files) == 1
    result = {"device": {**device, "api_level": api}, "app": app, **({"file": files[0]} if single else {"files": files}),
              "size": size, "adb": info, "notes": notes}
    if bar is not None:
        result["status_bar"] = {**bar, "fixed": dict(DEMO_FIXED, hidden_status_icons=list(DEMO_HIDDEN_ICONS))}
    if plan is not None:
        summary = {"original": original, "wait_seconds": plan["wait"], "restored": state["restored"],
                   "app_languages": shipped["locales"] if shipped["state"] == "read" else None,
                   "app_languages_check": {key: value for key, value in shipped.items() if key != "locales"}}
        if single:
            result["language"] = {"requested": languages[0], "applied": state["applied"][languages[0]],
                                  **app_language_fields(shipped, languages[0]), **summary}
        else:
            result["languages"] = {"items": [{"requested": language, "applied": state["applied"][language],
                                              **app_language_fields(shipped, language)} for language in languages], **summary}
            if identical:
                result["languages"]["identical"] = identical
            blank = [file["language"] for file in files if file["content_check"]["state"] == "nearly_one_color"]
            if blank:
                result["languages"]["nearly_one_color"] = blank
        if state.get("restore_command"):
            result["language" if single else "languages"]["restore_command"] = state["restore_command"]
    return result
