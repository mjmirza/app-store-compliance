"""Take a screenshot from an iOS Simulator that is already running, into a folder the person names.

Stage 1 lists the running simulators and takes one PNG. Stage 2 adds --language: with --relaunch the app, which must be
running already, is restarted in that language, the PNG is taken, and the app is started again without the language.
Stage 3 lets --language be given more than once: each language is restarted, waited for and shot in turn, into a folder of
its own under --out, and the app is started again without a language once, at the end.
Stage 5 adds --open-url: after each restart and its wait, a link the app itself declares (a custom URL scheme in its
Info.plist) is opened with `simctl openurl`, waited for, and only then the picture is taken, so a screen deep in the app can
be shot in every language. A web link is never opened, and the restart at the end puts the app back on its first screen.
Nothing here installs, deletes, erases or boots anything. A simulator or an app that is not running is reported and left
alone, and the app is restarted only when --relaunch is given.
With --language the simulator's own language and region are also read (`defaults read` of two global settings, never a
write) and compared with the languages asked for, so that the result says whether the keyboard and the system dialogs,
which this module never changes, are in the language of the shot. --require-system-language stops before any change
when they are not.

Every call to the system is `xcrun simctl <subcommand> ...` with a fixed program path and an argument list, never a
shell. A call runs only when it has exactly one of the shapes in `allowed_shape` (a flag or a trailing argument that is not
listed there is refused), every value that came from outside (a device ID, an app ID, a language) is checked against a
pattern first, and every call has a timeout. What a shot can change on the device, the status bar and the running app,
is put back in a `finally`; when that fails the result says how to put it back by hand.

The pictures go only to the folder given with --out, which is outside the Launch Tower workspace and repository and is not
a store pack (07_submission, 02_images). Nothing is saved in Launch Tower: the result names paths, sizes and hashes, and
nothing is stored or sent."""
import hashlib
import json
import os
import plistlib
import signal
import re
import subprocess
import sys
import time
from pathlib import Path
from xml.parsers.expat import ExpatError

from assets import inspect_png
import png_pixels
import screenshot_sizes

XCRUN = "/usr/bin/xcrun"
# The simctl subcommands this module may call, each only in the shapes of `allowed_shape`. None of them boots, installs,
# erases or deletes anything; `launch` restarts an app that is already running, and only on request, and `openurl` hands the
# system a link whose scheme the app itself declares, and only on request.
ALLOWED = ("list", "io", "status_bar", "spawn", "launch", "get_app_container", "openurl")
# `spawn` runs only two things inside the simulator: `launchctl list`, and `defaults read NSGlobalDomain <key>` for the
# keys below (the simulator's own language list and region). Nothing is written to the device's settings.
SYSTEM_KEYS = ("AppleLanguages", "AppleLocale")
SYSTEM_LANGUAGES_LIMIT = 10
SYSTEM_LOCALE = re.compile(r"[A-Za-z0-9_@=;.-]{2,40}")
UDID = re.compile(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")
APP_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,154}")
# A language tag: language, then an optional script (Hans) and an optional region (JP, 419). Nothing else is accepted.
LANGUAGE = re.compile(r"([A-Za-z]{2,3})(?:-([A-Za-z]{4}))?(?:-([A-Za-z]{2}|[0-9]{3}))?")
LOCALE = re.compile(r"[a-z]{2,3}_[A-Z]{2}")
REGION_ONLY = re.compile(r"[a-z]{2,3}-[A-Z]{2}")
# A URL scheme as RFC 3986 section 3.1 writes it (read on 2026-12-09): a letter, then letters, digits, "+", "-" or ".". The
# 32-character limit is this module's own, not the RFC's.
URL_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]{0,31}")
# Schemes that never belong to an app's own screen: a web page, a file, or script. They are refused whoever declares them.
WEB_SCHEMES = ("http", "https", "file", "ftp", "data", "javascript", "about", "blob")
OPEN_URL_LIMIT = 2048  # this module's own safety limit, not a store or system value
OPEN_SHOWN_LIMIT = 200
PACK_FOLDERS = ("07_submission", "02_images")
FILE_LIMIT = 64 * 1024 * 1024
MAX_SHOTS = 99
# Seconds between the restart and the shot. Read on a real simulator on 2026-12-09 (Xcode 27.2, Settings app, a Mac with a
# load average near 4): 4 seconds gave a blank white picture, 5 and more gave the screen. 8 leaves room above that.
WAIT_DEFAULT = 8
WAIT_MAX = 120
# Seconds between opening the link and the shot, and its upper limit.
OPEN_WAIT_DEFAULT = 3
OPEN_WAIT_MAX = 60

# A picture is "nearly one colour" when its most common colour covers this share of it: a launch screen or a white screen shot
# before the app drew still has the status bar on it, so the picture is never exactly one colour. This is a first value, to be
# replaced by what real pictures give (docs/DEVICE-CAPTURE.md says what was measured).
NEARLY_ONE_COLOR = 0.99
LANGUAGE_LIST_LIMIT = 20
PLIST_LIMIT = 1024 * 1024
DECLARED_LIMIT = 200
LANGUAGES_MAX = 10
# What Apple's own Simulator shows in a store photo: the same fixed values on every device, set once and cleared.
TIDY = ["--time", "9:41", "--dataNetwork", "wifi", "--wifiMode", "active", "--wifiBars", "3", "--cellularMode", "active",
        "--cellularBars", "4", "--operatorName", "", "--batteryState", "charged", "--batteryLevel", "100"]
NO_XCODE = "Xcodeのコマンド（xcrun simctl）を実行できません。Xcodeを入れ、`xcode-select -p` が通る状態にしてください。"


def valid_udid(value):
    return isinstance(value, str) and UDID.fullmatch(value) is not None


def valid_app_id(value):
    return isinstance(value, str) and APP_ID.fullmatch(value) is not None


def canonical_language(value):
    """`ja-jp` -> `ja-JP`, `zh-hans` -> `zh-Hans`. None when the text is not a language tag of the accepted shape."""
    match = LANGUAGE.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None
    base, script, region = match.groups()
    return "-".join([base.lower()] + ([script.capitalize()] if script else []) + ([region.upper()] if region else []))


def default_locale(language):
    """`ja-JP` -> `ja_JP`. Only a language that names a region and nothing else gives one; `ja` or `zh-Hans` do not."""
    return language.replace("-", "_") if REGION_ONLY.fullmatch(language) else None


def valid_language_argument(text):
    """The `(ja-JP)` form `-AppleLanguages` takes. Only the canonical spelling is passed on."""
    return (isinstance(text, str) and len(text) > 2 and text[0] == "(" and text[-1] == ")"
            and canonical_language(text[1:-1]) == text[1:-1])


def open_url_problem(value):
    """Why `value` cannot be opened, in the person's words, or None when its shape is fine. Only the shape is judged: the
    characters (visible ASCII, no space, control or non-ASCII character), the length, and a scheme in front of a colon with
    something after it. A letter always comes first, so the text can never be read as an option. Whether the app handles the
    scheme is checked separately, against the app's own Info.plist."""
    if not isinstance(value, str) or not value:
        return "--open-url は、myapp://screen のようなリンクを指定してください。"
    if len(value) > OPEN_URL_LIMIT:
        return f"--open-url が長すぎます（{OPEN_URL_LIMIT}文字までです）。"
    if any(not "!" <= char <= "~" for char in value):
        return ("--open-url に、空白・改行・制御文字・ASCII以外の文字は使えません。"
                "日本語などは、自分でパーセントエンコード（%E3%81%82 の形）して書いてください。")
    scheme, _, rest = value.partition(":")  # without a colon there is nothing after it either
    if not rest or URL_SCHEME.fullmatch(scheme) is None:
        return "--open-url は、英字で始まるスキーム、「:」、その続きの順に書いてください（myapp://screen のように）。"
    if scheme.lower() in WEB_SCHEMES:
        return (f"--open-url に「{scheme.lower()}」のリンクは使えません。このコマンドが開くのは、アプリ自身が"
                "Info.plistに宣言した独自のスキームのリンクだけです（Webページやファイルは開きません）。")
    return None


def valid_open_url(value):
    return open_url_problem(value) is None


def public_url(url):
    """(the link up to its first `?` or `#`, whether something followed). A query or a fragment often carries a token or an
    address, so it is never put in a result, a note or an error."""
    cuts = [index for index in (url.find("?"), url.find("#")) if index >= 0]
    cut = min(cuts) if cuts else len(url)
    shown = url[:cut]
    return (shown if len(shown) <= OPEN_SHOWN_LIMIT else shown[:OPEN_SHOWN_LIMIT] + "…"), cut < len(url)


def allowed_shape(args):
    """Whether `args` is exactly one of the calls this module makes. Anything else, such as a `--console` or `--stdout`
    flag, a command after `spawn`, or another container, is refused before it reaches the system."""
    sub, rest = (args[0], args[1:]) if args else (None, [])
    if sub == "list":
        return rest == ["-j", "devices"]
    if sub == "spawn":
        if len(rest) == 3:
            return valid_udid(rest[0]) and rest[1:] == ["launchctl", "list"]
        return (len(rest) == 5 and valid_udid(rest[0]) and rest[1:4] == ["defaults", "read", "NSGlobalDomain"]
                and rest[4] in SYSTEM_KEYS)
    if sub == "get_app_container":
        return len(rest) == 2 and valid_udid(rest[0]) and valid_app_id(rest[1])
    if sub == "openurl":
        # `xcrun simctl help openurl` (Xcode 27.2, read on 2026-12-09) gives only "Usage: simctl openurl <device> <URL>".
        return len(rest) == 2 and valid_udid(rest[0]) and valid_open_url(rest[1])
    if sub == "status_bar":
        return len(rest) >= 2 and valid_udid(rest[0]) and rest[1:] in (["list"], ["clear"], ["override", *TIDY])
    if sub == "io":
        return (len(rest) == 5 and valid_udid(rest[0]) and rest[1:4] == ["screenshot", "--type=png", "--mask=ignored"]
                and os.path.isabs(rest[4]) and rest[4].endswith(".part"))
    if sub == "launch":
        if len(rest) < 3 or rest[0] != "--terminate-running-process" or not valid_udid(rest[1]) or not valid_app_id(rest[2]):
            return False
        extra = rest[3:]
        if not extra:
            return True
        if extra[:1] != ["-AppleLanguages"] or len(extra) not in (2, 4) or not valid_language_argument(extra[1]):
            return False
        return len(extra) == 2 or (extra[2] == "-AppleLocale" and LOCALE.fullmatch(extra[3]) is not None)
    return False


def simctl(args, timeout):
    """(returncode, stdout, stderr) of one `xcrun simctl` call. Only a call of an allowed shape runs; nothing goes through a shell."""
    if (not args or args[0] not in ALLOWED or not all(isinstance(item, str) and "\0" not in item for item in args)
            or not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0 or not allowed_shape(args)):
        raise ValueError("simctlの呼び出しが許可された形ではありません。")
    try:
        done = subprocess.run([XCRUN, "simctl", *args], capture_output=True, encoding="utf-8", errors="replace",
                              timeout=timeout, stdin=subprocess.DEVNULL, shell=False, check=False)
    except FileNotFoundError:
        raise ValueError(NO_XCODE) from None
    except subprocess.TimeoutExpired:
        raise ValueError(f"simctl {args[0]} が{timeout}秒で終わりませんでした。シミュレータの状態を確認してください。") from None
    except OSError:
        raise ValueError(NO_XCODE) from None
    return done.returncode, done.stdout or "", done.stderr or ""


def kind_of(identifier, name):
    """iphone, ipad or other, from the device type the simulator reports."""
    text = str(identifier or name or "").rsplit(".", 1)[-1].lower()
    return "iphone" if text.startswith("iphone") else "ipad" if text.startswith("ipad") else "other"


def booted_devices():
    """The simulators that are running now. This never starts one."""
    code, out, _ = simctl(["list", "-j", "devices"], 20)
    try:
        listed = json.loads(out)["devices"]
        if code or not isinstance(listed, dict):
            raise ValueError()
    except (ValueError, KeyError, TypeError):
        raise ValueError("simctlの一覧を読めませんでした。Xcodeの状態を確認してください。") from None
    found = []
    for runtime, items in listed.items():
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict) or item.get("state") != "Booted" or not valid_udid(item.get("udid")):
                continue
            name = str(item.get("name") or "")
            found.append({"udid": item["udid"], "name": "".join(ch for ch in name if ch.isprintable())[:100],
                          "runtime": str(runtime).rsplit(".", 1)[-1][:60],
                          "kind": kind_of(item.get("deviceTypeIdentifier"), name)})
    return sorted(found, key=lambda device: (device["name"], device["udid"]))


def list_devices():
    devices = booted_devices()
    notes = ["起動中のシミュレータだけを出します。このコマンドはシミュレータを起動しません。"]
    if not devices:
        notes.append("起動中のシミュレータがありません。Xcodeのシミュレータを自分で起動し、撮る画面まで進めてください。")
    return {"devices": devices, "count": len(devices), "notes": notes}


def app_running(udid, app):
    """Whether the app is running on the simulator, read from the simulator's own process list. It is not started."""
    code, out, _ = simctl(["spawn", udid, "launchctl", "list"], 15)
    if code:
        raise ValueError("起動中のアプリの一覧を読めませんでした。シミュレータの状態を確認してください。")
    # The simulator lists a running app as `UIKitApplication:<bundle ID>[...]` (read on a real iOS 27.2 simulator, Xcode 27.2, on 2026-12-09).
    return f"UIKitApplication:{app}[" in out


def installed_bundle(udid, app):
    """The installed .app folder of the app, from the simulator. Read only: nothing is installed or changed."""
    code, out, _ = simctl(["get_app_container", udid, app], 15)
    line = out.strip()
    if code or not line or "\n" in line or "\0" in line:
        raise ValueError("アプリの場所を取得できませんでした。そのシミュレータにアプリが入っているか確認してください。")
    path = Path(line)
    if not path.is_absolute() or path.suffix != ".app" or not path.is_dir():
        raise ValueError("アプリの場所を取得できませんでした。そのシミュレータにアプリが入っているか確認してください。")
    return path


def app_languages(bundle):
    """The languages the app ships, from the `<language>.lproj` folders in its bundle (Base is not a language)."""
    return sorted({entry.name[:-len(".lproj")] for entry in Path(bundle).iterdir()
                   if entry.name.endswith(".lproj") and entry.name != "Base.lproj" and entry.is_dir()})


def read_info_plist(bundle):
    """The app's Info.plist as a dict, or None when it is missing, a link, too large or unreadable. Read only."""
    path = Path(bundle) / "Info.plist"
    try:
        # A link, a folder, a pipe or a device is not read: opening a pipe would wait for a writer that never comes.
        if path.is_symlink() or not path.is_file():
            return None
        with open(path, "rb") as handle:
            raw = handle.read(PLIST_LIMIT + 1)
        if len(raw) > PLIST_LIMIT:
            return None
        info = plistlib.loads(raw)
    except (OSError, ValueError, ExpatError, OverflowError, RecursionError):
        return None
    return info if isinstance(info, dict) else None


def declared_languages(bundle):
    """The languages the app declares in `CFBundleLocalizations` of its Info.plist, which Apple's page (read on 2026-12-09)
    calls "the localizations handled manually by your app": an app that translates in code, or has only `Base.lproj`, names
    its languages there. An app of that kind (ImageCrate, in the iOS 27.2 simulator) switched to English with
    `-AppleLanguages (en)` although it has no `en.lproj`. Only entries that are a language tag of the accepted shape are taken
    (`pt_BR` is read as `pt-BR`; `Base`, a wildcard and anything else is left out). An Info.plist that is missing, a link, too
    large or unreadable gives no language, and the folders alone decide, as before."""
    info = read_info_plist(bundle)
    entries = info.get("CFBundleLocalizations") if info is not None else None
    if not isinstance(entries, list):
        return []
    found = set()
    for entry in entries[:DECLARED_LIMIT]:
        language = canonical_language(entry.replace("_", "-")) if isinstance(entry, str) else None
        if language is not None:
            found.add(language)
    return sorted(found)


def declared_url_schemes(bundle):
    """The URL schemes the app declares itself, in lowercase: `CFBundleURLSchemes` of each entry of `CFBundleURLTypes` in its
    Info.plist (Apple's pages, read on 2026-12-09: "A list of URL schemes supported by the app", an array of dictionaries,
    each with an array of strings). Only a name of the accepted shape is taken. An Info.plist that cannot be read gives none."""
    info = read_info_plist(bundle)
    types = info.get("CFBundleURLTypes") if info is not None else None
    if not isinstance(types, list):
        return []
    found = set()
    for entry in types[:DECLARED_LIMIT]:
        schemes = entry.get("CFBundleURLSchemes") if isinstance(entry, dict) else None
        for scheme in schemes[:DECLARED_LIMIT] if isinstance(schemes, list) else []:
            if isinstance(scheme, str) and URL_SCHEME.fullmatch(scheme) is not None:
                found.add(scheme.lower())
    return sorted(found)


def check_open_scheme(bundle, scheme):
    """Refuse a link whose scheme the app does not declare, before anything is changed: the link would open another app, or
    nothing. The app's own declaration is the only thing checked; another app may declare the same scheme."""
    declared = declared_url_schemes(bundle)
    if scheme.lower() in declared:
        return
    shown = "、".join(declared[:LANGUAGE_LIST_LIMIT]) + ("…" if len(declared) > LANGUAGE_LIST_LIMIT else "")
    raise ValueError(f"そのアプリは、リンクのスキーム「{scheme.lower()}」を宣言していないため、リンクを開きませんでした。"
                     f"アプリが宣言しているスキーム（Info.plistのCFBundleURLTypes）: {shown or 'なし'}。"
                     "アプリが自分で宣言したスキームのリンクだけを開きます。")


def match_language(language, available):
    """The folder that would serve `language`: the exact tag, then it without the region, then without the script.
    Case does not matter, and neither does `-` against `_`: Apple's own apps name their folders `pt_BR.lproj`, `en_GB.lproj`
    and `es_419.lproj` (read in the iOS 27.2 simulator on 2026-12-09), while the launch argument is written `pt-BR`. When one
    app has both spellings of a folder, the one with the hyphen is taken. None when the app has no folder for it."""
    folders = {name.lower().replace("_", "-"): name for name in sorted(available, reverse=True)}
    for tag in language_candidates(language):
        found = folders.get(tag)
        if found is not None:
            return found
    return None


# Chinese written with a region but no script: the script that region writes in, so `zh-TW` reaches a `zh-Hant` folder and
# `zh-CN` a `zh-Hans` one. These are the likely subtags of the Unicode CLDR (likelySubtags: zh-TW, zh-HK and zh-MO give
# zh-Hant, zh-CN and zh-SG give zh-Hans); only regions whose script is settled there are listed, and plain `zh` gets none.
CHINESE_SCRIPTS = {"tw": "hant", "hk": "hant", "mo": "hant", "cn": "hans", "sg": "hans"}


def language_candidates(language):
    """The folder names, in lowercase with hyphens, that can serve `language`, best first: the exact tag, then shorter ones.
    For Chinese with a region and no script, the region's script is tried after the exact tag and before plain `zh`."""
    parts = language.lower().replace("_", "-").split("-")
    tags = ["-".join(parts[:count]) for count in range(len(parts), 0, -1)]
    script = CHINESE_SCRIPTS.get(parts[1]) if parts[0] == "zh" and len(parts) > 1 else None
    if script is not None:
        full = ["zh", script, *parts[1:]]
        tags = tags[:-1] + ["-".join(full[:count]) for count in range(len(full), 1, -1)] + ["zh"]
    return tags


def check_app_languages(udid, app, languages):
    """Refuse every language the app does not ship, before anything is changed: a shot would silently be in another
    language. The bundle is read once for all of them. The app's languages are its `<language>.lproj` folders and the
    languages its Info.plist declares; a folder wins when a language has both. Neither is a promise that the strings are
    translated. `folders` names, for each language, the folder or declaration that serves it, and `declared_only` lists
    the languages that only a declaration serves."""
    try:
        bundle = installed_bundle(udid, app)
        folders = app_languages(bundle)
    except OSError:
        raise ValueError("アプリの言語フォルダを読めませんでした。") from None
    declared = declared_languages(bundle)
    available = sorted(set(folders) | set(declared))

    def key(name):
        return name.lower().replace("_", "-")

    folder_names = {key(name): name for name in sorted(folders, reverse=True)}
    matched, declared_only = {}, {}
    for language in languages:
        found = match_language(language, available)
        if found is not None and key(found) in folder_names:
            found = folder_names[key(found)]
        elif found is not None:
            declared_only[language] = found
        matched[language] = found
    missing = [language for language, name in matched.items() if name is None]
    if missing:
        shown = "、".join(available[:LANGUAGE_LIST_LIMIT]) + ("…" if len(available) > LANGUAGE_LIST_LIMIT else "")
        raise ValueError(f"そのアプリに言語{''.join(f'「{language}」' for language in missing)}が入っていないため、撮りませんでした。"
                         f"アプリが持つ言語（言語フォルダと、Info.plistのCFBundleLocalizationsの宣言）: {shown or 'なし'}。"
                         "別の言語を指定してください。")
    return {"folders": matched, "declared_only": declared_only, "available": available[:LANGUAGE_LIST_LIMIT], "bundle": bundle}


def matched_fields(shipped, language):
    """What the result says about the folder that serves a language; for a language only a declaration serves, no folder
    and the declared tag instead."""
    if language in shipped["declared_only"]:
        return {"matched_folder": None, "matched_declaration": shipped["declared_only"][language]}
    return {"matched_folder": shipped["folders"][language]}


def check_open_options(open_url, open_wait):
    """The values of --open-url (once) and --open-wait. None when no link was asked for."""
    if open_url is None:
        if open_wait is not None:
            raise ValueError("--open-wait は、--open-url と一緒に指定してください。")
        return None
    links = [open_url] if isinstance(open_url, str) else open_url
    if not isinstance(links, (list, tuple)) or len(links) != 1:
        raise ValueError("--open-url は、1回の実行に1つだけ指定できます。別の画面を撮るときは、リンクを変えてもう一度実行してください。")
    problem = open_url_problem(links[0])
    if problem is not None:
        raise ValueError(problem)
    seconds = OPEN_WAIT_DEFAULT if open_wait is None else open_wait
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not 0 <= seconds <= OPEN_WAIT_MAX:
        raise ValueError(f"--open-wait は、0〜{OPEN_WAIT_MAX}秒の整数で指定してください。")
    return {"url": links[0], "scheme": links[0].partition(":")[0].lower(), "wait": seconds}


def split_language_argument(entry):
    """`en=en_GB` -> (`en`, `en_GB`); `en` -> (`en`, None). The first `=` splits the pair, and a second one, an empty side or
    a region that is not of the `en_GB` form is refused. Anything that is not text goes on unchanged for the language check."""
    if not isinstance(entry, str) or "=" not in entry:
        return entry, None
    tag, _, locale = entry.partition("=")
    if not tag or not locale or "=" in locale:
        raise ValueError("--language に地域を付けるときは、en=en_GB のように「言語=地域」の形で1つだけ指定してください。")
    if LOCALE.fullmatch(locale) is None:
        raise ValueError("--language の「言語=地域」の地域は、en_GB のような形で指定してください。")
    return tag, locale


def language_part_differs(language, locale):
    """Whether the language of a locale (`en` of `en_GB`) is another one than the language it is asked for (`ja` of `ja-JP`).
    Only the form is compared: `no` and `nb` are the same to a person and differ here, so the answer is a note, never a refusal."""
    return language.split("-")[0] != locale.split("_")[0]


def defaults_strings(text):
    """The strings of a `defaults read` array: `(`, one string a line (quoted unless it is plain, a comma after all but the
    last), `)`. None when the text is not of that shape; an empty array gives an empty list."""
    lines = [line.strip() for line in text.strip().splitlines()]
    if len(lines) < 2 or lines[0] != "(" or lines[-1] != ")":
        return None
    found = []
    for line in lines[1:-1]:
        line = line.rstrip(",").strip()
        if len(line) >= 2 and line[0] == line[-1] == '"':
            line = line[1:-1]
        found.append(line)
    return found


def read_system_language(udid):
    """The simulator's own language list and region, from its global settings (`AppleLanguages`, whose first entry is the
    language the system is in, and `AppleLocale`), by `defaults read` only: nothing is written. `primary` is None when
    the language could not be read; the region is only reported, never compared. The values are the simulator's own
    text, so only entries of a language tag's shape are kept."""
    def read(key):
        try:
            code, out, _ = simctl(["spawn", udid, "defaults", "read", "NSGlobalDomain", key], 15)
        except ValueError:
            return None
        return out if code == 0 else None

    listed = defaults_strings(read("AppleLanguages") or "")
    languages = []
    for entry in (listed or [])[:SYSTEM_LANGUAGES_LIMIT]:
        language = canonical_language(entry)
        if language is not None and language not in languages:
            languages.append(language)
    raw = (read("AppleLocale") or "").strip()
    return {"primary": languages[0] if languages else None, "languages": languages,
            "locale": raw if SYSTEM_LOCALE.fullmatch(raw) else None}


def system_relation(primary, requested):
    """How the simulator's own language relates to a language asked for, tag against tag: `same` (one tag is the other
    with more parts, so `zh-Hans` and `zh-Hans-CN` are the same, and so are `en` and `en-US`), `other_variant` (the
    same language with another script or region: `en-US` and `en-GB`, `zh-Hans` and `zh-Hant`; `zh-CN` and `zh-Hans-CN`
    are not known to be the same and are reported so), `different`, or `unknown` when the system's could not be read."""
    if primary is None:
        return "unknown"
    system, asked = primary.lower().split("-"), requested.lower().split("-")
    if system[0] != asked[0]:
        return "different"
    shared = min(len(system), len(asked))
    return "same" if system[:shared] == asked[:shared] else "other_variant"


def system_language(udid, plan):
    """What the simulator's own language is, and how it relates to each language asked for. Read before anything is changed."""
    system = read_system_language(udid)
    system["requested"] = [{"language": item["language"], "relation": system_relation(system["primary"], item["language"])}
                           for item in plan["items"]]
    system["required"] = plan["require_system"]
    return system


def require_system_match(system):
    """Refuse, before anything is changed, a language that is not the simulator's own when --require-system-language says
    so. The simulator's language is only read here; this module never changes it."""
    for entry in system["requested"]:
        if entry["relation"] == "same":
            continue
        if entry["relation"] == "unknown":
            raise ValueError("シミュレータ本体の言語を読めなかったため、--require-system-language を満たすか確かめられず、撮りませんでした。"
                             "--require-system-language なしで撮るか、設定アプリで本体の言語を確かめてください。")
        variant = entry["relation"] == "other_variant"
        raise ValueError(f"シミュレータ本体の言語は「{system['primary']}」で、指定した言語「{entry['language']}」とは"
                         + ("同じ言語ですが、字体や地域の書き方が違います" if variant else "違う言語です")
                         + "。--require-system-language のため、撮りませんでした。このコマンドは本体の言語を変えません。"
                         + (f"本体の書き方（「{system['primary']}」）に合わせて --language を指定するか、" if variant else "")
                         + "その言語にしたシミュレータを `device-capture list` で選んで `--device` に渡すか、"
                           "設定アプリで本体の言語を変えてから実行してください。")


def check_language_options(languages, relaunch, locale, wait, app, require_system=False, open_url=None,
                           open_wait=None):
    """The values of --language (once or several times, each as `tag` or `tag=locale`), --relaunch, --locale, --wait and
    --require-system-language, and of --open-url and --open-wait, before anything else. None when no language was asked for."""
    if languages is None or (isinstance(languages, (list, tuple)) and not languages):
        if relaunch or locale is not None or wait is not None:
            raise ValueError("--relaunch・--locale・--wait は、--language と一緒に指定してください。")
        if open_url is not None or open_wait is not None:
            raise ValueError("--open-url・--open-wait は、--language と一緒に指定してください。リンクを開いた画面は、"
                             "アプリを言語の指定なしで再起動するまで残るため、言語ごとの再起動と組にして使います。")
        if require_system:
            raise ValueError("--require-system-language は、--language と一緒に指定してください。")
        return None
    if app is None or not relaunch:
        raise ValueError("--language は、--app（再起動するアプリ）と --relaunch（再起動してよい）の両方と一緒に指定してください。"
                         "言語を切り替えるにはアプリを終了して起動し直す必要があるため、明示したときだけ行います。")
    asked = [languages] if isinstance(languages, str) else languages
    pairs = [split_language_argument(entry) for entry in asked] if isinstance(asked, (list, tuple)) else [(None, None)]
    canonical = [canonical_language(tag) for tag, _ in pairs]
    if None in canonical:
        raise ValueError("--language は、ja・en-US・zh-Hans のような言語の形で指定してください。")
    if len(canonical) > LANGUAGES_MAX:
        raise ValueError(f"--language は、1回に{LANGUAGES_MAX}個までです。言語ごとにアプリを再起動して待つので、分けて実行してください。")
    repeated = sorted({language for language in canonical if canonical.count(language) > 1})
    if repeated:
        raise ValueError("--language に同じ言語が重複しています（大文字小文字の違いは同じ言語として数えます）: " + "、".join(repeated))
    given = {language: place for language, (_, place) in zip(canonical, pairs) if place is not None}
    if given and locale is not None:
        raise ValueError("--locale と、--language の「言語=地域」の形は、一緒には使えません。どちらか一方にしてください。")
    if locale is not None and len(canonical) > 1:
        raise ValueError("--locale は、言語を1つだけ指定したときに使えます。複数の言語では、どの言語の地域か決められないため、"
                         "--language en=en_GB のように言語ごとに地域を付けるか、ja-JP のように地域まで書いた言語から自動で作ります。")
    if require_system and len(canonical) > 1:
        raise ValueError("--require-system-language は、言語を1つだけ指定したときに使えます。シミュレータ本体の言語は1つなので、"
                         "複数の言語を同時には満たせません。言語ごとにシミュレータを用意し、`--device` を変えて1つずつ実行してください。")
    if locale is not None and (not isinstance(locale, str) or LOCALE.fullmatch(locale) is None):
        raise ValueError("--locale は、ja_JP のような形で指定してください。")
    if locale is not None:
        given = {canonical[0]: locale}
    seconds = WAIT_DEFAULT if wait is None else wait
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not 0 <= seconds <= WAIT_MAX:
        raise ValueError(f"--wait は、0〜{WAIT_MAX}秒の整数で指定してください。")
    link = check_open_options(open_url, open_wait)
    # `locale_given`: any region was passed by the person, as --locale or as `tag=locale`; `explicit` names which languages.
    return {"app": app, "locale_given": bool(given), "explicit": list(given), "wait": seconds,
            "require_system": bool(require_system),
            "items": [{"language": language, "locale": given[language] if language in given else default_locale(language)}
                      for language in canonical], **({"open": link} if link is not None else {})}


def launch_app(udid, app, language=None, locale=None):
    """Restart the running app, with the language given or, without one, as the simulator itself would start it."""
    args = ["launch", "--terminate-running-process", udid, app]
    if language is not None:
        args += ["-AppleLanguages", f"({language})"]
        if locale is not None:
            args += ["-AppleLocale", locale]
    code, _, _ = simctl(args, 30)
    if code:
        raise ValueError("アプリを再起動できませんでした。")


def keep_out_of_guarded(resolved, workspace, root):
    """Refuse a folder inside the Launch Tower workspace, the playbook, or a store pack."""
    for guarded in (Path(workspace).resolve(), Path(root).resolve()):
        if resolved == guarded or guarded in resolved.parents:
            raise ValueError("出力先は、Launch Towerの作業領域とリポジトリの外のフォルダにしてください。")
    if any(part in PACK_FOLDERS for part in resolved.parts):
        raise ValueError("出力先は、素材パック（07_submission・02_images）の中には指定できません。"
                         "撮影した画像は、確認してから自分でパックへ入れてください。")


def check_out(out, workspace, root):
    """The folder the pictures go to. It may already hold files; none is replaced."""
    path = Path(out).expanduser()
    if path.is_symlink():
        raise ValueError("出力先にリンクは指定できません。")
    resolved = path.resolve()
    keep_out_of_guarded(resolved, workspace, root)
    if resolved.exists() and not resolved.is_dir():
        raise ValueError("出力先はフォルダにしてください。")
    if not resolved.exists() and not resolved.parent.is_dir():
        raise ValueError("出力先の親フォルダが見つかりません。")
    return resolved


def check_language_folders(folder, languages, workspace, root):
    """The folders a run of several languages writes into, one per language under `folder`, before anything is changed.
    None may be a link (it could lead out of the folder, into a store pack), none may be a file, and none may be full."""
    for language in languages:
        path = folder / language
        if path.is_symlink():
            raise ValueError(f"出力先の中の「{language}」フォルダがリンクです。リンクの先に書き込まないよう、変更せずに中止しました。")
        keep_out_of_guarded(path.resolve(), workspace, root)
        if path.exists() and not path.is_dir():
            raise ValueError(f"出力先の中の「{language}」がフォルダではありません。")
        if path.is_dir():
            next_name(path)


def next_name(folder):
    for number in range(1, MAX_SHOTS + 1):
        if not (folder / f"{number:02d}.png").exists():
            return f"{number:02d}.png"
    raise ValueError(f"出力先に{MAX_SHOTS}枚あります。別のフォルダを指定してください。")


# What `simctl status_bar <device> list` printed on a simulator with nothing overridden (Xcode 27.2, iOS 27.2, read on a real
# simulator on 2026-12-09): two header lines and nothing else. One line `Key: value` per override follows them
# (`Time: 1:11` after `override --time 1:11`).
STATUS_BAR_HEADER = "Current Status Bar Overrides:"


def status_bar_is_clear(text):
    """Whether `status_bar list` says nothing is overridden. Anything else is taken as someone's own overrides, which a
    clear afterwards would erase, so the tidy is not applied."""
    stripped = text.strip()
    if not stripped or re.fullmatch(r"(?i)(there are )?no (status bar )?overrides?( set| active| in effect)?\.?", stripped) is not None:
        return True
    lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    return len(lines) == 2 and lines[0] == STATUS_BAR_HEADER and re.fullmatch(r"=+", lines[1]) is not None


def restore_status_bar(udid, bar):
    """Clear the tidy status bar when it was changed. Says how to do it by hand when that fails."""
    if not bar["changed"]:
        return
    try:
        code, _, _ = simctl(["status_bar", udid, "clear"], 15)
        bar["restored"] = code == 0
    except ValueError:
        bar["restored"] = False
    if not bar["restored"]:
        bar["restore_command"] = f"xcrun simctl status_bar {udid} clear"


# The relaunch passes no arguments: it cannot know the ones the app was first started with, so it never claims them back.
RELAUNCH_ARGUMENTS = "最初に起動したときの起動引数（Xcodeのスキームで付けたものなど）は付けていないため、その引数で動かしていたときは、Xcodeなどからもう一度起動し直してください（画面は起動直後の状態です）。"


def restore_app(udid, app, state):
    """Start the app again without a language when it was restarted with one. Says how to do it by hand when that fails."""
    if not state["changed"]:
        return
    try:
        launch_app(udid, app)
        state["restored"] = True
    except ValueError:
        state["restored"] = False
    if not state["restored"]:
        state["restore_command"] = f"xcrun simctl launch --terminate-running-process {udid} {app}"


def tidy_status_bar(udid, bar):
    """Set the tidy status bar, unless it already has someone's overrides. `bar` says that a clear is owed."""
    code, listed, _ = simctl(["status_bar", udid, "list"], 15)
    if code:
        raise ValueError("ステータスバーの状態を読めなかったので、変更せずに中止しました。")
    if not status_bar_is_clear(listed):
        raise ValueError("このシミュレータにはステータスバーの上書きが残っています。消すと元に戻せないため、"
                         "変更せずに中止しました。`--clean-status-bar` なしで撮るか、自分で消してから実行してください。")
    bar["changed"] = True  # From here a clear is owed, even when the override call itself fails part way.
    code, _, _ = simctl(["status_bar", udid, "override", *TIDY], 15)
    if code:
        raise ValueError("ステータスバーを整えられませんでした。")


def restart(udid, plan, item, state):
    """Restart the running app in one language and wait until it is up. `state` says that a restart is owed."""
    state["changed"] = True  # From here a restart is owed: the app may be stopped even when the launch then fails.
    launch_app(udid, plan["app"], item["language"], item["locale"])
    time.sleep(plan["wait"])
    if not app_running(udid, plan["app"]):
        raise ValueError("言語を指定して再起動したアプリが、起動した状態になっていません。")


def open_link(udid, plan):
    """Open the link on the simulator, wait, and check that the app is still running. `simctl openurl` hands the link to the
    system, which gives it to the app that declares the scheme; whether that app came to the front is not read back. The
    link is never put in a message: its query may hold a token."""
    link = plan["open"]
    code, _, _ = simctl(["openurl", udid, link["url"]], 30)
    if code:
        raise ValueError("リンクを開けませんでした（simctl openurl が失敗しました）。リンクの形と、アプリがそのスキームを処理できる状態か確認してください。")
    time.sleep(link["wait"])
    if not app_running(udid, plan["app"]):
        raise ValueError("リンクを開いた後、アプリが起動した状態になっていません。リンクがアプリを終了させた可能性があります。")


def reach(udid, plan, item, state):
    """Restart the app in one language and, when a link was asked for, open it: the screen the shot is taken of."""
    restart(udid, plan, item, state)
    if plan.get("open") is not None:
        open_link(udid, plan)


def grab(udid, folder):
    """Take one PNG into `folder`: created when missing, and removed again when nothing ends up in it."""
    part = None
    created = not folder.exists()
    try:
        folder.mkdir(exist_ok=True)
        part = folder / f".shot-{udid[:8]}.part"
        part.unlink(missing_ok=True)
        code, _, _ = simctl(["io", udid, "screenshot", "--type=png", "--mask=ignored", str(part)], 30)
        if code or not part.is_file():
            raise ValueError("画面を撮れませんでした。シミュレータが起動していて、画面が表示されているか確認してください。")
        if part.stat().st_size > FILE_LIMIT:
            raise ValueError("画像が大きすぎます。")
        data = part.read_bytes()
        try:
            width, height, _, alpha = inspect_png(data)
        except ValueError:
            raise ValueError("撮れたファイルがPNGとして読めませんでした。") from None
        name = next_name(folder)
        target = folder / name
        if target.exists():
            raise ValueError("同じ名前のファイルが同時にできたため、上書きせずに中止しました。もう一度実行してください。")
        part.rename(target)
        part = None
        return {"name": name, "path": str(target), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                "width": width, "height": height, "alpha": alpha}
    finally:
        if part is not None:
            part.unlink(missing_ok=True)
        if created and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def shoot(udid, folder, tidy, bar, plan=None, state=None):
    """Take one PNG into `folder`. `bar` and `state` are updated as the status bar and the app change, so the caller
    always knows what is owed."""
    if tidy:
        tidy_status_bar(udid, bar)
    if plan is not None:
        reach(udid, plan, plan["items"][0], state)
    return grab(udid, folder)


def shoot_many(udid, folder, tidy, bar, plan, state, taken):
    """One PNG per language, each into a folder of its own under `folder`, the status bar tidied once. What is taken is
    put in `taken` as it goes, so a failure part way still knows what was kept. Nothing taken is ever deleted."""
    created = not folder.exists()
    try:
        if tidy:
            tidy_status_bar(udid, bar)
        folder.mkdir(exist_ok=True)
        for item in plan["items"]:
            try:
                reach(udid, plan, item, state)
                file = grab(udid, folder / item["language"])
            except ValueError as error:
                raise ValueError(f"言語「{item['language']}」の撮影で止まりました。{error}") from None
            taken.append({"language": item["language"], **file})
    finally:
        if created and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def terminate(number, frame):
    raise SystemExit(128 + number)


def catch_signals():
    """Make a terminate or hang-up signal unwind like an interrupt, so the language is put back when the command is stopped.
    The earlier handlers are returned; nothing is changed away from the main thread, where handlers cannot be set."""
    saved = {}
    for number in (signal.SIGTERM, signal.SIGHUP):
        try:
            saved[number] = signal.signal(number, terminate)
        except ValueError:
            pass
    return saved


def release_signals(saved):
    for number, handler in saved.items():
        if handler is not None:
            signal.signal(number, handler)


def put_back(udid, bar, plan, state):
    """Undo what the shot changed on the device: the app first, then the status bar. Each is tried even if the other fails."""
    try:
        if plan is not None:
            restore_app(udid, plan["app"], state)
    finally:
        restore_status_bar(udid, bar)


def take(udid, out, tidy, plan=None):
    """Take the PNGs into `out` (one for no language or one, one per language for several); the status bar and the app
    are put back, once, whether the shots worked or not. Returns the files, the status bar's story and the app's. A
    failure says which pictures were kept and what could not be put back and how to, in the same message."""
    bar = {"requested": tidy, "changed": False, "restored": None}
    state = {"changed": False, "restored": None}
    taken = []
    # Said before anything changes, so even a forced stop leaves the way back on the screen.
    undo = [*([f"xcrun simctl status_bar {udid} clear"] if tidy else []),
            *([f"xcrun simctl launch --terminate-running-process {udid} {plan['app']}"] if plan is not None else [])]
    if undo:
        print("撮影のために端末の表示を一時的に変えます。途中で止まって戻らなかったときは、次で戻せます: " + " ; ".join(undo),
              file=sys.stderr)
    # A terminate or hang-up signal unwinds like an interrupt, so the device is put back as it is for Ctrl-C.
    saved = catch_signals()
    try:
        return take_caught(udid, out, tidy, plan, bar, state, taken)
    finally:
        release_signals(saved)


def take_caught(udid, out, tidy, plan, bar, state, taken):
    try:
        if plan is not None and len(plan["items"]) > 1:
            shoot_many(udid, Path(out), tidy, bar, plan, state, taken)
            files = taken
        else:
            files = [shoot(udid, Path(out), tidy, bar, plan, state)]
    except BaseException as error:
        put_back(udid, bar, plan, state)
        notes = []
        if taken:
            notes.append("ここまでに撮れた画像は、削除せずに残してあります: " + "、".join(file["path"] for file in taken) + "。")
        owed = [command for command in (state.get("restore_command"), bar.get("restore_command")) if command]
        if owed:
            notes.append("さらに、元に戻せなかったものがあります。次を実行して戻してください: " + " ; ".join(owed))
        if isinstance(error, ValueError) and notes:
            raise ValueError(f"{error} " + " ".join(notes)) from None
        raise
    put_back(udid, bar, plan, state)
    return files, bar, state


def describe_size(width, height, kind):
    """Which Apple device size this pixel size can be treated as, from the sizes read from Apple's page."""
    classes, problem = screenshot_sizes.size_classes()
    if problem:
        return {"state": "unverified", "message": problem, "classes": []}
    wanted = kind if kind in ("iphone", "ipad") else None
    matches = screenshot_sizes.classify(width, height, wanted, classes)
    if not matches:
        return {"state": "not_listed", "classes": [],
                "message": f"{width}×{height} は、Appleの公式ページに載っている画面サイズにありません。"
                           "推測で当てはめません。別の機種のシミュレータで撮り直すか、公式ページの寸法を確認してください。"}
    first = matches[0]
    return {"state": "stale" if first["stale"] else "listed",
            "classes": [{"id": item["id"], "title": item["title"]} for item in matches],
            "message": f"{width}×{height} は「{first['title']}」として扱えます。"
                       + ("（確認から日数がたっています。公式ページで再確認してください）" if first["stale"] else "")}


def language_notes(plan, shipped, state, files, system=None):
    """What the person has to know about the language shots: what was restarted, what was put back, what stayed as it was."""
    items = plan["items"]
    notes = []
    after = "リンクを開いた後の画面" if plan.get("open") is not None else "再起動直後の画面"
    if len(items) == 1:
        notes.append(f"アプリを「{items[0]['language']}」で再起動してから撮りました。撮れたのは{after}で、"
                     "再起動前に開いていた画面には戻りません。")
        if state["restored"]:
            notes.append("撮影後、アプリを言語の指定なしで再起動し直しました。アプリはシミュレータの言語で動きます。"
                         + RELAUNCH_ARGUMENTS)
        else:
            notes.append("アプリを言語の指定なしで再起動し直せませんでした。次を実行して戻してください: " + state["restore_command"])
        if items[0]["locale"] is None:
            notes.append("地域（--locale）を渡していないため、地域の書式（短い日付の並び、数値の区切り、通貨など）はシミュレータの設定のままです。"
                         "曜日や月の名前など、文字で書く部分は言語に従って変わることがあります。")
    else:
        names = "、".join(f"「{item['language']}」" for item in items)
        notes.append(f"アプリを{names}の順に、1つずつ再起動して撮りました。撮れたのは各言語での{after}で、"
                     "再起動前に開いていた画面には戻りません。画像は、言語ごとのフォルダに入れました。")
        if state["restored"]:
            notes.append("全部撮り終えた後、アプリを言語の指定なしで1回だけ再起動し直しました。アプリはシミュレータの言語で動きます。"
                         + RELAUNCH_ARGUMENTS)
        else:
            notes.append("アプリを言語の指定なしで再起動し直せませんでした。次を実行して戻してください: " + state["restore_command"])
        bare = [item["language"] for item in items if item["locale"] is None]
        if bare:
            notes.append("地域（--locale）を渡していない言語があります: " + "、".join(bare)
                         + "。その言語では、地域の書式（短い日付の並び、数値の区切り、通貨など）はシミュレータの設定のままです。"
                         "曜日や月の名前など、文字で書く部分は言語に従って変わることがあります。"
                         "言語ごとに地域を渡すには、--language zh-Hans=zh_CN のように「言語=地域」の形で指定します。")
        by_source = {}
        for item in items:
            by_source.setdefault((shipped["folders"][item["language"]], item["language"] in shipped["declared_only"]), []).append(item["language"])
        for (name, only_declared), languages in by_source.items():
            if len(languages) > 1:
                where = f"同じ宣言「{name}」" if only_declared else f"同じ言語フォルダ「{name}」"
                notes.append(f"{'、'.join(f'「{language}」' for language in languages)} は、アプリでは{where}から"
                             "表示されるため、文字は同じになります。")
        sizes = {(file["width"], file["height"]) for file in files}
        if len(sizes) > 1:
            notes.append("画像の寸法が言語ごとに違います。撮影の途中で画面の向きや機種を変えていないか確認してください。"
                         "寸法の判定は、最初の画像のものです。")
    explicit = [item for item in items if item["language"] in plan["explicit"]]
    if explicit:
        notes.append("渡された地域は、形（en_GB のような形）だけを確認しています: "
                     + "、".join(f"「{item['language']}」→ {item['locale']}" for item in explicit)
                     + "。その地域が実在するか、画面の日付や数値の形式が実際に変わったかは確かめていません。撮った画像で確かめてください。")
        differs = [item for item in explicit if language_part_differs(item["language"], item["locale"])]
        if differs:
            notes.append("言語と地域の言語部分が違うものがあります: "
                         + "、".join(f"「{item['language']}」→ {item['locale']}" for item in differs)
                         + "。意図した組み合わせか確かめてください（文字の言語と、日付や数値の形式が別の言語圏になります）。")
    declared = [item["language"] for item in items if item["language"] in shipped["declared_only"]]
    if declared:
        notes.append(f"{'、'.join(f'「{language}」' for language in declared)} は、アプリの言語フォルダではなく、Info.plistのCFBundleLocalizationsに"
                     "宣言された言語として扱いました。コードで多言語化したアプリでは指定どおり切り替わりますが、宣言は翻訳済みの証明では"
                     "ありません。撮った画像で確かめてください。")
    notes.extend(system_language_notes(system))
    return notes


def system_language_notes(system):
    """What the person has to know about the simulator's own language: it was not changed, what it is, and whether the
    system's screens (the keyboard, the permission dialogs) can be in the language of the shot. `system` is None when it
    was not read."""
    kept = "シミュレータ本体の言語は変えていません"
    if system is None:
        return [kept + "。キーボードや権限のダイアログなど、システムの画面は元の言語のままです。"]
    if system["primary"] is None:
        return [kept + "。本体の言語を読めなかったため、指定した言語と同じかは確かめていません。"
                "キーボードや権限のダイアログなど、システムの画面は本体の言語のままです。"]
    kept += f"（本体の言語: 「{system['primary']}」）"
    by_relation = {}
    for entry in system["requested"]:
        by_relation.setdefault(entry["relation"], []).append(entry["language"])

    def named(relation):
        return "、".join(f"「{language}」" for language in by_relation[relation])

    if set(by_relation) == {"same"}:
        return [kept + "。指定した言語と同じなので、キーボードや権限のダイアログなど、システムの画面も同じ言語のはずです。撮った画像で確かめてください。"]
    notes = []
    if "same" in by_relation:
        notes.append(kept + f"。{named('same')} は本体の言語と同じなので、システムの画面も同じ言語のはずです。撮った画像で確かめてください。")
        kept = None
    if "other_variant" in by_relation:
        notes.append((kept + "。" if kept else "") + f"{named('other_variant')} は本体の言語と同じ言語ですが、字体や地域の書き方が違います。"
                     "キーボードや権限のダイアログなど、システムの画面は本体の言語のままです。")
        kept = None
    if "different" in by_relation:
        notes.append((kept + "。" if kept else "") + f"{named('different')} は本体の言語と違うため、キーボードや権限のダイアログなど、"
                     "システムの画面は本体の言語のままです。")
    notes.append("システムの画面まで言語を揃えるには、言語ごとにシミュレータを用意し、その言語にしてから `--device` で選んで撮ってください。"
                 "`--require-system-language` を付けると、本体の言語が指定と合わないときに、何も変えずに止まります（docs/DEVICE-CAPTURE.md）。")
    return notes


def open_notes(plan):
    """What the person has to know about the link that was opened before each shot."""
    link = plan["open"]
    shown, has_query = public_url(link["url"])
    notes = [f"各言語で、再起動して待った後に、リンク「{shown}」を開き、{link['wait']}秒待ってから撮りました。"
             "リンクでアプリの画面が開いたか、アプリが前面に出ているかは、このコマンドは確認していません。"
             "撮った画像で、開きたい画面になっているか確かめてください。",
             "リンクを開くのは、アプリの中で操作を1回行うのと同じです。アプリのデータを変えるリンクは、元に戻せません。",
             f"確かめたのは、アプリが自分のInfo.plistにスキーム「{link['scheme']}」を宣言していることだけです。"
             "同じスキームを別のアプリが宣言している場合に、どのアプリが開くかは分かりません。"]
    if has_query:
        notes.append("リンクの「?」や「#」以降は、結果にも注記にも出していません。")
    return notes


def identical_languages(files):
    """The languages whose pictures are the same, byte for byte. A language that did not take effect gives such a picture."""
    by_hash = {}
    for file in files:
        by_hash.setdefault(file["sha256"], []).append(file["language"])
    return [languages for languages in by_hash.values() if len(languages) > 1]


UNCHECKED = {
    "not_png": "PNGとして読めませんでした。", "truncated": "PNGとして読めませんでした。", "unreadable": "PNGの中身を読めませんでした。",
    "unsupported_format": "この形式のPNG（8ビットのRGB・RGBA以外）は判定の対象外です。",
    "interlaced": "インターレースのPNGは判定の対象外です。", "too_large": "画像が大きすぎて、判定しませんでした。",
    "too_slow": "判定に時間がかかりすぎるため、途中でやめました。", "no_array": "判定に必要な機能がこのPythonにありません。",
    "error": "判定の途中で予期しないエラーが起きました。",
}


def check_content(path):
    """How much of a saved picture is one colour: `varied`, `nearly_one_color`, or `unchecked` with the reason. This never
    raises, never changes the picture and never stops a shot: a picture that cannot be judged is still a picture. The
    colour and its share are given when the whole picture was read, which is always so for a nearly one colour picture; a
    picture that is plainly not one colour is not read to the end and has neither."""
    try:
        found = png_pixels.dominant_color(Path(path).read_bytes(), NEARLY_ONE_COLOR)
    except Exception:  # The shot is taken and the device is put back; whatever goes wrong here is only a check that did not run.
        found = {"state": "unchecked", "reason": "error"}
    if found["state"] != "ok":
        return {"state": "unchecked", "reason": found["reason"], "message": UNCHECKED.get(found["reason"], UNCHECKED["error"])}
    check = {"state": "varied", "threshold": NEARLY_ONE_COLOR}
    if found["complete"]:
        check.update(dominant_color=found["color"], dominant_share=found["count"] * 10000 // found["pixels"] / 10000)
        if found["share"] >= NEARLY_ONE_COLOR:
            check["state"] = "nearly_one_color"
    return check


def content_notes(files, plan):
    """What the person has to know about pictures that look like a launch screen or a screen not drawn yet, or that could not
    be judged. Nothing is said about a picture that is `varied`: that check cannot tell a real screen from one that only
    looks like one."""
    many = len(files) > 1
    blank, unchecked = [], []
    for file in files:
        label = f"「{file['language']}」" if many else ""
        check = file["content_check"]
        if check["state"] == "nearly_one_color":
            blank.append(f"{label}（{check['dominant_color']}が{check['dominant_share'] * 100:.2f}%）" if many
                         else f"{check['dominant_color']}が全体の{check['dominant_share'] * 100:.2f}%")
        elif check["state"] == "unchecked":
            unchecked.append(f"{label}（{check['message']}）" if many else check["message"])
    notes = []
    if blank:
        share = f"{NEARLY_ONE_COLOR * 100:g}%"
        where = f"次の言語の画像が、ほぼ1色（同じ1色が全体の{share}以上）でした: {'、'.join(blank)}。" if many \
            else f"撮れた画像は、ほぼ1色（同じ1色が全体の{share}以上）でした（{blank[0]}）。"
        if plan is not None and plan.get("open") is not None:
            advice = (f"リンクを開いてから撮るまでの待ちは{plan['open']['wait']}秒でした。--open-wait を長くして撮り直すと、"
                      "リンク先の画面が出てから撮れることがあります。")
        elif plan is not None:
            advice = f"再起動から撮るまでの待ちは{plan['wait']}秒でした。--wait を長くして撮り直すと、画面が出てから撮れることがあります。"
        else:
            advice = "撮りたい画面がシミュレータに出ているか確認してください。"
        notes.append(where + "起動画面や、画面が出る前の画像を撮った可能性があります。画像は消さずに残してあります。"
                     "本当にその色の画面なら、そのままで構いません。" + advice)
    if unchecked:
        head = "判定できなかった画像があります: " + "、".join(unchecked) if many else "撮れた画像は、ほぼ1色かどうかを判定できませんでした。" + unchecked[0]
        notes.append(head + " 画像を見て、撮りたい画面になっているか確認してください。")
    return notes


def shot(udid, out, app, tidy, workspace, root, language=None, relaunch=False, locale=None, wait=None,
         require_system_language=False, open_url=None, open_wait=None):
    """The whole command for one shot, or for one shot per language. Nothing is changed unless the checks before it pass."""
    if not valid_udid(udid):
        raise ValueError("--device は、`device-capture list` に出た端末ID（UUID）を指定してください。")
    if app is not None and not valid_app_id(app):
        raise ValueError("--app は、バンドルIDの形（英数字・ピリオド・ハイフン・アンダースコア）にしてください。")
    plan = check_language_options(language, relaunch, locale, wait, app, require_system_language, open_url, open_wait)
    folder = check_out(out, workspace, root)
    languages = [item["language"] for item in plan["items"]] if plan is not None else []
    if len(languages) > 1:
        check_language_folders(folder, languages, workspace, root)
    device = next((item for item in booted_devices() if item["udid"].lower() == udid.lower()), None)
    if device is None:
        raise ValueError("その端末は起動中のシミュレータにありません。このコマンドは起動しません。"
                         "`device-capture list` で確認し、シミュレータを自分で起動してください。")
    notes = []
    if app is not None:
        if not app_running(device["udid"], app):
            raise ValueError("そのアプリは、このシミュレータで起動していません。このコマンドはアプリを起動しません。"
                             "自分で起動し、撮る画面まで進めてから実行してください。")
    else:
        notes.append("--app がないため、アプリが起動しているかは確認していません。")
    shipped = check_app_languages(device["udid"], app, languages) if plan is not None else None
    if plan is not None and plan.get("open") is not None:
        check_open_scheme(shipped["bundle"], plan["open"]["scheme"])
    system = system_language(device["udid"], plan) if plan is not None else None
    if system is not None and plan["require_system"]:
        require_system_match(system)
    files, bar, state = take(device["udid"], folder, tidy, plan)
    for file in files:
        file["content_check"] = check_content(file["path"])
    if bar["changed"] and bar["restored"]:
        notes.append("ステータスバーを撮影のために整え、撮影後に元に戻しました。")
    if bar["changed"] and not bar["restored"]:
        notes.append("ステータスバーを元に戻せませんでした。次を実行して戻してください: " + bar["restore_command"])
    identical = identical_languages(files) if len(files) > 1 else []
    if plan is not None:
        notes.extend(language_notes(plan, shipped, state, files, system))
        if plan.get("open") is not None:
            notes.extend(open_notes(plan))
    if identical:
        notes.append("言語が違うのに、同じ画像になったものがあります: "
                     + " / ".join("、".join(f"「{language}」" for language in group) for group in identical)
                     + "。言語の指定が効いていない（アプリが言語を切り替えられていない）可能性があります。"
                     "文字のない画面を撮ったときは、同じ画像になることもあります。")
    notes.extend(content_notes(files, plan))
    notes.append("撮った画像は素材パックには入れていません。確認してから自分でパックへ入れてください。")
    single = plan is None or len(plan["items"]) == 1
    result = {"device": device, "app": app, **({"file": files[0]} if single else {"files": files}),
              "size": describe_size(files[0]["width"], files[0]["height"], device["kind"]), "status_bar": bar, "notes": notes}
    if plan is not None:
        result["system_language"] = {key: system[key] for key in ("primary", "languages", "locale", "requested", "required")}
        details = {"app_languages": shipped["available"], "wait_seconds": plan["wait"], "relaunched": True, "restored": state["restored"]}
        if single:
            item = plan["items"][0]
            result["language"] = {"requested": item["language"], "locale": item["locale"],
                                  **matched_fields(shipped, item["language"]), **details}
        else:
            result["languages"] = {"items": [{"requested": item["language"], "locale": item["locale"],
                                              **matched_fields(shipped, item["language"])} for item in plan["items"]],
                                   **details}
            if identical:
                result["languages"]["identical"] = identical
            if any(file["content_check"]["state"] == "nearly_one_color" for file in files):
                result["languages"]["nearly_one_color"] = [file["language"] for file in files
                                                           if file["content_check"]["state"] == "nearly_one_color"]
        if state.get("restore_command"):
            result["language" if single else "languages"]["restore_command"] = state["restore_command"]
        if plan.get("open") is not None:
            shown, has_query = public_url(plan["open"]["url"])
            result["open_url"] = {"shown": shown, "scheme": plan["open"]["scheme"], "has_query": has_query,
                                  "wait_seconds": plan["open"]["wait"], "declared_by_app": True, "front_checked": False}
    return result
