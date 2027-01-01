#!/usr/bin/env python3
"""Audit a built .ipa, .apk or .aab before upload. Run it with --help for the checks and exit codes."""

import datetime
import importlib.util
import json
import os
import plistlib
import re
import struct
import sys
import zipfile
import zlib

USAGE = (
    "Audit a built app file before upload. Reads an .ipa, .apk or .aab and needs nothing but Python 3.\n"
    "\n"
    "The guard reads source. This reads what the store receives, so it also sees what a library,\n"
    "a plugin or the build itself added.\n"
    "\n"
    "  Android  the merged manifest, 16 KB page size of every 64-bit native library, ZIP alignment,\n"
    "           64-bit pairs, and a debug certificate\n"
    "  iOS      the built Info.plist, the SDK, the provisioning profile, every embedded framework\n"
    "           (privacy manifest, signature, CPU types), privacy manifests and required reason APIs\n"
    "\n"
    "Usage:\n"
    "    artifact-audit.py <file.ipa|file.apk|file.aab> [more files]\n"
    "    artifact-audit.py <file> --json          the same result as JSON\n"
    "\n"
    "Nothing is unpacked to disk, nothing is sent anywhere, and no file is changed.\n"
    "\n"
    "Exit codes: 0 no critical finding, 1 a file could not be read in full, 2 a critical finding.\n"
)

PAGE = 0x4000
MAX_PART = 1 << 30  # a larger single part is reported as not read
MAX_SMALL = 64 << 20  # manifests and plists
SIXTEEN_KB_ENFORCED = datetime.date(2027, 2, 1)  # developer.android.com/guide/practices/page-sizes, read 2027-01-01
TARGET_FLOOR = 36  # support.google.com/googleplay/android-developer/answer/11926878, since 2026-08-31
IOS_SDK_FLOOR = 26  # developer.apple.com/news/upcoming-requirements, since 2026-04-28

# developer.apple.com/support/third-party-SDK-requirements, read 2027-01-01
LISTED_SDKS = """Abseil AFNetworking Alamofire AppAuth BoringSSL openssl_grpc Capacitor Charts connectivity_plus
Cordova device_info_plus DKImagePickerController DKPhotoGallery FBAEMKit FBLPromises FBSDKCoreKit
FBSDKCoreKit_Basics FBSDKLoginKit FBSDKShareKit file_picker FirebaseABTesting FirebaseAuth FirebaseCore
FirebaseCoreDiagnostics FirebaseCoreExtension FirebaseCoreInternal FirebaseCrashlytics FirebaseDynamicLinks
FirebaseFirestore FirebaseInstallations FirebaseMessaging FirebaseRemoteConfig Flutter flutter_inappwebview
flutter_local_notifications fluttertoast FMDB geolocator_apple GoogleDataTransport GoogleSignIn
GoogleToolboxForMac GoogleUtilities grpcpp GTMAppAuth GTMSessionFetcher hermes image_picker_ios IQKeyboardManager
IQKeyboardManagerSwift Kingfisher leveldb Lottie MBProgressHUD nanopb OneSignal OneSignalCore OneSignalExtension
OneSignalOutcomes OpenSSL OrderedSet package_info package_info_plus path_provider path_provider_ios Promises
Protobuf Reachability RealmSwift RxCocoa RxRelay RxSwift SDWebImage share_plus shared_preferences_ios SnapKit
sqflite Starscream SVProgressHUD SwiftyGif SwiftyJSON Toast UnityFramework url_launcher url_launcher_ios
video_player_avfoundation wakelock webview_flutter_wkwebview""".split()
LISTED = {n.casefold(): n for n in LISTED_SDKS}

# The symbols Apple lists for each required reason API category that a binary imports by name.
REASON_APIS = {
    "NSPrivacyAccessedAPICategoryUserDefaults": (b"_OBJC_CLASS_$_NSUserDefaults",),
    "NSPrivacyAccessedAPICategoryFileTimestamp": (b"_stat", b"_fstat", b"_fstatat", b"_lstat", b"_getattrlist"),
    "NSPrivacyAccessedAPICategorySystemBootTime": (b"_mach_absolute_time",),
    "NSPrivacyAccessedAPICategoryDiskSpace": (b"_statfs", b"_statvfs", b"_fstatfs", b"_fstatvfs"),
}

AND = "http://schemas.android.com/apk/res/android"
ATTR_IDS = {
    0x01010003: "name",
    0x0101000F: "debuggable",
    0x01010010: "exported",
    0x0101020C: "minSdkVersion",
    0x01010270: "targetSdkVersion",
    0x01010272: "testOnly",
    0x0101028E: "required",
    0x01010599: "foregroundServiceType",
}
P = "android.permission."
# Play can approve each of these after a declaration, so none of them blocks here.
SENSITIVE = (
    ((P + "ACCESS_BACKGROUND_LOCATION",), "high", "GOOGLE-PERM-BACKGROUND-LOCATION", "Background location",
     "Justify it with a core feature and prominent disclosure, or remove it."),
    ((P + "MANAGE_EXTERNAL_STORAGE",), "high", "GOOGLE-PERM-ALL-FILES", "All files access",
     "Use scoped storage, or remove it. Play approves it only for a qualifying use case."),
    ((P + "READ_SMS", P + "SEND_SMS", P + "RECEIVE_SMS", P + "RECEIVE_MMS", P + "RECEIVE_WAP_PUSH", P + "READ_CALL_LOG",
      P + "WRITE_CALL_LOG", P + "PROCESS_OUTGOING_CALLS"), "high", "GOOGLE-PERM-SMS-CALLLOG", "SMS or Call Log access",
     "Complete the permissions declaration for an approved core use case, or remove it."),
    ((P + "QUERY_ALL_PACKAGES",), "high", "ANDROID-QUERY-ALL-PACKAGES", "QUERY_ALL_PACKAGES",
     "Name the packages in a queries element, or qualify for a permitted use case."),
    ((P + "READ_MEDIA_IMAGES", P + "READ_MEDIA_VIDEO"), "high", "GOOGLE-PHOTO-VIDEO-PERMISSIONS-DECLARATION",
     "Broad photo or video access", "Use the Android photo picker, or complete the declaration in Play Console."),
    (("com.google.android.gms.permission.AD_ID",), "medium", "ANDROID-ADVERTISING-ID", "The advertising ID permission",
     "Declare advertising ID use in Play Console. If no feature needs it, remove it with tools:node=\"remove\"."),
)
RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


class Unread(Exception):
    """A part of the file that could not be read, so no verdict covers it."""


class Report:
    def __init__(self, path):
        self.path, self.kind = path, ""
        self.findings, self.notes, self.unread = [], [], []

    def add(self, sev, ident, title, fix, where=()):
        self.findings.append({"severity": sev, "id": ident, "title": title, "fix": fix, "where": list(where)})

    def count(self, sev):
        return sum(f["severity"] == sev for f in self.findings)


# ----- the ZIP container -----
def part_head(zf, info, size):
    """The first bytes of a part, without reading the rest."""
    with zf.open(info) as fh:
        return fh.read(size)


def part(zf, info, limit=MAX_SMALL):
    if info.file_size > limit:
        raise Unread(f"{info.filename} is larger than {limit >> 20} MB")
    with zf.open(info) as fh:
        data = fh.read(limit + 1)
    if len(data) > limit:
        raise Unread(f"{info.filename} is larger than {limit >> 20} MB")
    return data


def data_offset(fh, info):
    """Where the bytes of a stored part start. The local header can be longer than the central one."""
    fh.seek(info.header_offset)
    head = fh.read(30)
    if len(head) != 30 or head[:4] != b"PK\x03\x04":
        raise Unread(f"{info.filename} has a damaged ZIP header")
    name_len, extra_len = struct.unpack("<HH", head[26:30])
    return info.header_offset + 30 + name_len + extra_len


# ----- the Android manifest, binary XML in an APK and a protocol buffer in a bundle -----
class Node:
    def __init__(self, name):
        self.name, self.attrs, self.kids = name, {}, []

    def walk(self, *names):
        for kid in self.kids:
            if not names or kid.name in names:
                yield kid
            yield from kid.walk(*names)

    def get(self, name):
        return self.attrs.get(name)


def _utf8_len(data, at):
    n = data[at]
    if n & 0x80:
        return ((n & 0x7F) << 8) | data[at + 1], at + 2
    return n, at + 1


def _string_pool(data, at):
    header, _, count, _, flags, start, _ = struct.unpack_from("<HIIIIII", data, at + 2)
    out = []
    for i in range(count):
        p = at + start + struct.unpack_from("<I", data, at + header + 4 * i)[0]
        if flags & 0x100:
            _, p = _utf8_len(data, p)
            n, p = _utf8_len(data, p)
            out.append(data[p:p + n].decode("utf-8", "replace"))
        else:
            n = struct.unpack_from("<H", data, p)[0]
            p += 2
            if n & 0x8000:
                n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", data, p)[0]
                p += 2
            out.append(data[p:p + 2 * n].decode("utf-16-le", "replace"))
    return out


def parse_axml(data):
    if len(data) < 8 or struct.unpack_from("<H", data)[0] != 0x0003:
        raise Unread("AndroidManifest.xml is not binary Android XML")
    strings, ids, stack, root = [], [], [Node("")], None
    at, end = struct.unpack_from("<H", data, 2)[0], min(len(data), struct.unpack_from("<I", data, 4)[0])

    def text(i):
        return strings[i] if 0 <= i < len(strings) else ""

    while at + 8 <= end:
        kind, head, size = struct.unpack_from("<HHI", data, at)
        if size < 8 or at + size > end:
            raise Unread("AndroidManifest.xml is cut off")
        if kind == 0x0001 and not strings:
            strings = _string_pool(data, at)
        elif kind == 0x0180:
            ids = struct.unpack_from(f"<{(size - head) // 4}I", data, at + head)
        elif kind == 0x0102:
            _, name, a_start, a_size, a_count = struct.unpack_from("<iiHHH", data, at + head)
            node = Node(text(name))
            for i in range(a_count):
                a = at + head + a_start + i * a_size
                a_ns, a_name, raw, _, _, v_type, value = struct.unpack_from("<iiiHBBi", data, a)
                # The resource id names an attribute even when a shrinker emptied its text.
                known = ATTR_IDS.get(ids[a_name]) if 0 <= a_name < len(ids) else None
                if v_type == 0x03:
                    val = text(value)
                elif v_type == 0x12:
                    val = "true" if value else "false"
                elif v_type in (0x10, 0x11):
                    val = str(value & 0xFFFFFFFF if v_type == 0x11 else value)
                elif v_type in (0x01, 0x02):
                    val = "@%08x" % (value & 0xFFFFFFFF)
                else:
                    val = text(raw)
                key = known or text(a_name)
                # Only the android namespace may set a name this audit reads, so foo:debuggable cannot hide the real one.
                if known or a_ns < 0 or text(a_ns) == AND:
                    node.attrs.setdefault(key, val)
            stack[-1].kids.append(node)
            root = root or node
            stack.append(node)
        elif kind == 0x0103 and len(stack) > 1:
            stack.pop()
        at += size
    if root is None:
        raise Unread("AndroidManifest.xml holds no element")
    return root


def _varint(data, at):
    out = shift = 0
    while True:
        b = data[at]
        out |= (b & 0x7F) << shift
        at += 1
        if not b & 0x80:
            return out, at
        shift += 7
        if shift > 63:
            raise ValueError("bad number")


def _fields(data):
    """The fields of one protocol buffer message as (number, value)."""
    at = 0
    while at < len(data):
        tag, at = _varint(data, at)
        wire = tag & 7
        if wire == 0:
            val, at = _varint(data, at)
        elif wire in (1, 5):
            n = 8 if wire == 1 else 4
            val, at = data[at:at + n], at + n
        elif wire == 2:
            n, at = _varint(data, at)
            val, at = data[at:at + n], at + n
            if len(val) != n:
                raise ValueError("cut off")
        else:
            raise ValueError("unknown field type")
        yield tag >> 3, val


def parse_proto_xml(data, depth=0):
    if depth > 200:
        raise Unread("the bundle manifest is nested too deeply")
    for num, val in _fields(data):
        if num != 1:
            continue
        node = Node("")
        for n, v in _fields(val):
            if n == 3:
                node.name = v.decode("utf-8", "replace")
            elif n == 4:
                a = dict(_fields(v))
                ns, name = a.get(1, b"").decode("utf-8", "replace"), a.get(2, b"").decode("utf-8", "replace")
                known = ATTR_IDS.get(a.get(5))
                if known or ns in ("", AND):
                    val_text = a.get(3, b"").decode("utf-8", "replace")
                    node.attrs.setdefault(known or name, val_text or ("@" if 6 in a else ""))
            elif n == 5:
                kid = parse_proto_xml(v, depth + 1)
                if kid is not None:
                    node.kids.append(kid)
        return node
    return None


def number(text):
    return int(text) if text and re.fullmatch(r"\d+", text) else None


def check_manifest(rep, man, today):
    app = next((k for k in man.kids if k.name == "application"), Node("application"))
    sdk = next((k for k in man.kids if k.name == "uses-sdk"), Node("uses-sdk"))
    feats = {k.get("name") for k in man.kids if k.name == "uses-feature" and k.get("required") != "false"}
    floor, form = TARGET_FLOOR, ""
    if feats & {"android.hardware.type.watch", "android.hardware.type.automotive"}:
        floor, form = 35, " for Wear OS and Automotive"
    elif "android.software.leanback" in feats or any("xr" in (f or "").split(".") for f in feats):
        floor, form = 34, " for TV and XR"
    raw = sdk.get("targetSdkVersion") or sdk.get("minSdkVersion")
    target = number(raw)
    if target is None:
        rep.unread.append("the target API level in the merged manifest")
    elif target < floor:
        rep.add("critical", "GOOGLE-TARGET-API",
                f"The built app targets API {target}, below the API {floor} floor{form} Play enforces since 31 August 2026",
                f"Set targetSdk to {floor} or higher and build again.")
    for name, ident, title, fix in (
        ("debuggable", "ANDROID-DEBUGGABLE-RELEASE", "The merged manifest marks the app debuggable",
         "Build the release variant and remove android:debuggable. Play Console refuses a debuggable file."),
        ("testOnly", "ANDROID-TEST-ONLY-BUILD", "The merged manifest marks the app testOnly",
         "Build with Gradle's release task and not with the Run button in Android Studio. A testOnly app cannot be installed from Play."),
    ):
        value = app.get(name)
        if value == "true":
            rep.add("critical", ident, title, fix)
        elif value and value.startswith("@"):
            rep.notes.append(f"android:{name} is set through a resource, so its value was not read. Check it by hand.")
    perms = {k.get("name") for k in man.kids if k.name.startswith("uses-permission")}
    for names, sev, ident, label, fix in SENSITIVE:
        hit = sorted(perms & set(names))
        if hit:
            rep.add(sev, ident, f"{label} is in the merged manifest", fix + " A library can add a permission that your own manifest never names.", hit)
    unset, no_perm = [], []
    for c in app.walk("activity", "activity-alias", "service", "receiver"):
        if c.get("exported") is None and any(k.name == "intent-filter" for k in c.kids):
            unset.append(f"{c.name} {c.get('name') or '?'}")
        if c.name == "service" and c.get("foregroundServiceType") and P + "FOREGROUND_SERVICE" not in perms:
            no_perm.append(f"service {c.get('name') or '?'}")
    if unset and target is not None and target >= 31:
        rep.add("critical", "ANDROID-EXPORTED-MISSING", "A component with an intent filter does not set android:exported",
                "Set android:exported on each one. Android 12 and later refuse to install the app without it.", unset)
    if no_perm and target is not None and target >= 28:
        rep.add("high", "ANDROID-FGS-PERMISSION-MISSING", "A foreground service has no FOREGROUND_SERVICE permission",
                "Declare android.permission.FOREGROUND_SERVICE and the permission for its type. Without it, starting the service throws a SecurityException.", no_perm)
    if perms:
        rep.notes.append(f"Permissions in the merged manifest. {len(perms)}. Compare them with your Data safety form and your declarations in Play Console.")
    return target


# ----- native libraries -----
def elf_problem(zf, info):
    """(LOAD is not 16 KB aligned, RELRO ends inside a shared page) for one 64-bit library."""
    size = 4096
    head = part_head(zf, info, size)
    if len(head) < 64 or head[:4] != b"\x7fELF":
        raise Unread(f"{info.filename} is not a native library")
    if head[4] != 2:
        raise Unread(f"{info.filename} is a 32-bit library in a 64-bit folder")
    order = "<" if head[5] == 1 else ">"
    table, entry, count = struct.unpack_from(order + "Q", head, 32)[0], *struct.unpack_from(order + "HH", head, 54)
    need = table + entry * count
    if entry < 56 or not count or need > min(info.file_size, MAX_SMALL):
        raise Unread(f"{info.filename} has a damaged program header")
    if need > size:
        head = part_head(zf, info, need)
    loads, relro = [], []
    for i in range(count):
        kind, _, _, vaddr, _, _, memsz, align = struct.unpack_from(order + "IIQQQQQQ", head, table + i * entry)
        if kind == 1:
            loads.append((vaddr, memsz, align))
        elif kind == 0x6474E552:
            relro.append((vaddr, memsz))
    shared = False
    for vaddr, memsz in relro:
        stop = vaddr + memsz
        inside = [v + m for v, m, _ in loads if v <= vaddr and stop <= v + m]
        if stop % PAGE and not any(e == stop for e in inside):
            shared = True
    return any(a < PAGE or a % PAGE for _, _, a in loads), shared


def check_native(rep, zf, infos, target, today, aligned_zip):
    abis, bad_load, bad_relro, bad_zip = {}, [], [], []
    with open(rep.path, "rb") as raw:
        for info in infos:
            m = re.search(r"(?:^|/)lib/([^/]+)/[^/]+\.so$", info.filename)
            if not m:
                continue
            abis.setdefault(m.group(1), []).append(info.filename)
            if m.group(1) not in ("arm64-v8a", "x86_64"):
                continue
            try:
                load, relro = elf_problem(zf, info)
                if load:
                    bad_load.append(info.filename)
                elif relro:
                    bad_relro.append(info.filename)
                if aligned_zip and info.compress_type == zipfile.ZIP_STORED and data_offset(raw, info) % PAGE:
                    bad_zip.append(info.filename)
            except Unread as exc:
                rep.unread.append(str(exc))
    for narrow, wide in (("armeabi-v7a", "arm64-v8a"), ("x86", "x86_64")):
        if narrow in abis and wide not in abis:
            rep.add("high", "ANDROID-64BIT-ABI-MISSING", f"Native libraries ship for {narrow} and not for {wide}",
                    f"Build every native library for {wide} too. Play requires a 64-bit version of each one.", abis[narrow])
    if target is not None and target < 35:
        return  # the rule covers apps that target Android 15 and higher
    sev = "critical" if today >= SIXTEEN_KB_ENFORCED else "high"
    when = "Play refuses such an update from 1 February 2027."
    if bad_load:
        rep.add(sev, "ANDROID-16KB-PAGE-SIZE", "A 64-bit native library is not built for 16 KB memory pages",
                f"Update the library, or build it with NDK r28 or later. {when}", bad_load)
    if bad_zip:
        rep.add(sev, "ANDROID-16KB-ZIP-ALIGNMENT", "An uncompressed native library is not aligned to 16 KB inside the APK",
                f"Build with Android Gradle Plugin 8.5.1 or later, or run zipalign -P 16 4 before you sign. {when}", bad_zip)
    if bad_relro:
        rep.add("medium", "ANDROID-16KB-RELRO", "A native library can crash on a 16 KB device, because writable data shares the last read-only page",
                "Update the library, or build it with NDK r28 or later. Then test it on a 16 KB emulator.", bad_relro)


def signing_bytes(fh, zf):
    """The APK signing block and every JAR signature file, where the certificate sits."""
    out = b""
    for info in zf.infolist():
        if re.fullmatch(r"META-INF/[^/]+\.(RSA|DSA|EC)", info.filename, re.I):
            out += part(zf, info)
    fh.seek(0, os.SEEK_END)
    start = zf.start_dir
    if start >= 32:
        fh.seek(start - 24)
        tail = fh.read(24)
        if tail[8:] == b"APK Sig Block 42":
            size = struct.unpack("<Q", tail[:8])[0]
            if 24 <= size <= min(start - 8, MAX_SMALL):
                fh.seek(start - size)
                out += fh.read(size - 24)
    return out


def check_signing(rep, zf):
    with open(rep.path, "rb") as fh:
        blob = signing_bytes(fh, zf)
    if not blob:
        rep.add("high", "ANDROID-ARTIFACT-UNSIGNED", "The file is not signed",
                "Sign it with your upload key. Play Console refuses an unsigned file.")
    elif b"Android Debug" in blob:
        rep.add("critical", "ANDROID-DEBUG-CERTIFICATE", "The file is signed with the Android debug certificate",
                "Sign the release build with your upload key. Play Console refuses a file signed in debug mode.")


def audit_android(rep, zf, today):
    infos = zf.infolist()
    names = {i.filename: i for i in infos}
    bundle = "BundleConfig.pb" in names
    rep.kind = "Android App Bundle" if bundle else "Android APK"
    man = names.get("base/manifest/AndroidManifest.xml" if bundle else "AndroidManifest.xml")
    if man is None:
        raise Unread("no AndroidManifest.xml was found in the file")
    root = parse_proto_xml(part(zf, man)) if bundle else parse_axml(part(zf, man))
    if root is None or root.name != "manifest":
        raise Unread("AndroidManifest.xml does not start with a manifest element")
    target = check_manifest(rep, root, today)
    check_native(rep, zf, infos, target, today, aligned_zip=not bundle)
    check_signing(rep, zf)
    if bundle:
        opts = [v for n, v in _fields(part(zf, names["BundleConfig.pb"])) if n == 2]
        native = [v for o in opts for n, v in _fields(o) if n == 2]
        alignment = [v for o in native for n, v in _fields(o) if n == 2]
        if any("/lib/" in n and n.endswith(".so") for n in names) and 2 not in alignment and 3 not in alignment:
            rep.notes.append("This bundle does not ask for 16 KB ZIP alignment. Android Gradle Plugin 8.5.1 and later ask for it. "
                             "Check the APKs Play makes in the App bundle explorer.")
    else:
        table = names.get("resources.arsc")
        if table is not None and target is not None and target >= 30:
            with open(rep.path, "rb") as fh:
                off = data_offset(fh, table)
            if table.compress_type != zipfile.ZIP_STORED or off % 4:
                rep.add("critical", "ANDROID-RESOURCES-ARSC-ALIGNMENT", "resources.arsc is compressed or not aligned to 4 bytes",
                        "Run zipalign -P 16 4 on the APK before you sign it. Android 11 and later refuse to install it.")


# ----- iOS -----
class MachO:
    """The parts of one Mach-O file this audit needs. A fat file gives one slice per CPU type."""

    CPUS = {0x0100000C: "arm64", 0x01000007: "x86_64", 12: "armv7", 7: "i386", 0x0200000C: "arm64_32"}

    def __init__(self, data, name):
        self.slices = []
        magic = data[:4]
        if magic in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
            wide = magic[3] == 0xBF
            count = struct.unpack_from(">I", data, 4)[0]
            if count > 32:
                raise Unread(f"{name} is not an app binary")
            for i in range(count):
                if wide:
                    _, _, off, size = struct.unpack_from(">IIQQ", data, 8 + 32 * i)
                else:
                    _, _, off, size = struct.unpack_from(">IIII", data, 8 + 20 * i)
                self._slice(data, off, size, name)
        else:
            self._slice(data, 0, len(data), name)

    def _slice(self, data, base, size, name):
        magic = data[base:base + 4]
        if magic not in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe") or base + size > len(data):
            raise Unread(f"{name} is not an app binary")
        cpu, _, _, count = struct.unpack_from("<IIII", data, base + 4)
        at = base + (32 if magic[0] == 0xCF else 28)
        out = {"cpu": self.CPUS.get(cpu, hex(cpu)), "signed": False, "platform": None, "names": b"", "entitlements": {}}
        for _ in range(count):
            cmd, length = struct.unpack_from("<II", data, at)
            if length < 8 or at + length > base + size:
                raise Unread(f"{name} has a damaged header")
            if cmd == 0x02:
                off, n = struct.unpack_from("<II", data, at + 16)
                out["names"] = b"\0" + data[base + off:base + off + n] + b"\0"
            elif cmd == 0x32:
                out["platform"] = struct.unpack_from("<I", data, at + 8)[0]
            elif cmd == 0x1D:
                off, n = struct.unpack_from("<II", data, at + 8)
                out["signed"] = True
                out["entitlements"] = self._entitlements(data[base + off:base + off + n])
            at += length
        self.slices.append(out)

    @staticmethod
    def _entitlements(blob):
        if len(blob) < 12 or struct.unpack_from(">I", blob)[0] != 0xFADE0CC0:
            return {}
        for i in range(min(struct.unpack_from(">I", blob, 8)[0], 64)):
            _, off = struct.unpack_from(">II", blob, 12 + 8 * i)
            magic, size = struct.unpack_from(">II", blob, off)
            if magic == 0xFADE7171:
                return plistlib.loads(blob[off + 8:off + size])
        return {}

    def imports(self, symbol):
        return any(b"\0" + symbol + b"\0" in s["names"] for s in self.slices)


def manifest_checker():
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "validate-privacy-manifest.py")
    spec = importlib.util.spec_from_file_location("validate_privacy_manifest", here)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._validate


def listed_sdk(name):
    return LISTED.get(name.casefold())


def audit_ios(rep, zf):
    rep.kind = "iOS app"
    infos = {i.filename: i for i in zf.infolist()}
    apps = sorted({m.group(0) for m in (re.match(r"Payload/[^/]+\.app/", n) for n in infos) if m})
    if len(apps) != 1:
        raise Unread(f"Payload holds {len(apps)} apps, and one is expected")
    app = apps[0]

    def plist(name):
        data = plistlib.loads(part(zf, infos[name]))
        if not isinstance(data, dict):
            raise Unread(f"{name} is not a property list with keys")
        return data

    if app + "Info.plist" not in infos:
        raise Unread("no Info.plist was found in the app")
    info = plist(app + "Info.plist")

    # Built with the right SDK, for a device
    sdk = re.match(r"[a-z]+(\d+)", str(info.get("DTSDKName", "")))
    platform = str(info.get("DTPlatformName", ""))
    if "simulator" in platform:
        rep.add("critical", "APPLE-SIMULATOR-BUILD", "The app was built for the simulator",
                "Archive for Any iOS Device and export again. App Store Connect accepts only a device build.")
    if sdk is None:
        rep.unread.append("the SDK version in Info.plist (DTSDKName)")
    elif int(sdk.group(1)) < IOS_SDK_FLOOR and platform != "macosx":
        rep.add("critical", "APPLE-SDK-TOO-OLD", f"The app was built with {info['DTSDKName']}, and Apple requires the version 26 SDK since 28 April 2026",
                "Archive with Xcode 26 or later. This is the SDK, not the minimum iOS version your app supports.")
    low = re.match(r"(\d+)", str(info.get("MinimumOSVersion", "")))
    if low and int(low.group(1)) < 13 and platform == "iphoneos":
        rep.add("high", "APPLE-MIN-DEPLOYMENT-TARGET-IOS13", f"The app supports iOS {info['MinimumOSVersion']}, below iOS 13",
                "Raise IPHONEOS_DEPLOYMENT_TARGET to 13.0 or later.")
    if "ITSAppUsesNonExemptEncryption" not in info:
        rep.add("high", "APPLE-EXPORT-COMPLIANCE-MISSING", "ITSAppUsesNonExemptEncryption is not in the built Info.plist",
                "Set it in Info.plist, or the build waits in Missing Compliance.")
    blank = sorted(k for k, v in info.items() if k.startswith("NS") and k.endswith("UsageDescription")
                   and (not isinstance(v, str) or not v.strip() or "$(" in v))
    if blank:
        rep.add("critical", "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION", "A purpose string is empty or still holds a build variable in the built app",
                "Write the reason a person sees in the permission prompt, and check that the build fills in every variable.", blank)

    # Every bundle that carries code
    binaries = {}

    def binary(folder, exe):
        name = folder + exe
        if name not in infos:
            raise Unread(f"{name} is missing")
        if name not in binaries:
            binaries[name] = MachO(part(zf, infos[name], MAX_PART), name[len(app):])
        return binaries[name]

    main = None
    try:
        main = binary(app, str(info.get("CFBundleExecutable") or app.split("/")[1][:-4]))
    except (Unread, struct.error, ValueError) as exc:
        rep.unread.append(f"the app binary ({exc})")

    # Signed for the App Store
    profile = {}
    if app + "embedded.mobileprovision" in infos:
        blob = part(zf, infos[app + "embedded.mobileprovision"])
        m = re.search(rb"<\?xml.*?</plist>", blob, re.S)
        if m:
            profile = plistlib.loads(m.group(0))
        else:
            rep.unread.append("the provisioning profile")
    ents = [profile.get("Entitlements") or {}] + [s["entitlements"] for s in (main.slices if main else [])]
    why = []
    if any(e.get("get-task-allow") is True for e in ents):
        why.append("get-task-allow is true, so a debugger can attach")
    if profile.get("ProvisionedDevices"):
        why.append("the profile lists test devices")
    if profile.get("ProvisionsAllDevices"):
        why.append("the profile is for enterprise distribution")
    if why:
        rep.add("critical", "APPLE-NOT-APP-STORE-SIGNED", "The app is not signed for the App Store",
                "Export the archive again with the App Store Connect method.", why)

    folders = {}
    for n in infos:
        m = re.match(re.escape(app) + r"((?:.*/)?([^/]+)\.framework)/", n)
        if m and ".framework/" not in m.group(1) + "|":
            folders.setdefault(app + m.group(1) + "/", m.group(2))
    nested = sorted({m.group(1) for m in (re.match(re.escape(app) + r"(.*\.framework/Frameworks/[^/]+\.framework)/", n) for n in infos) if m})
    if nested:
        rep.add("critical", "APPLE-NESTED-FRAMEWORK", "A framework contains another framework",
                "Embed each framework in the app target only. In the inner target, set Embed to Do Not Embed. App Store Connect refuses nested bundles.", nested)

    unsigned, simulator, webview, no_manifest, no_origin = [], [], [], [], []
    signatures = {n.split("/")[-1].split(".")[0].casefold() for n in infos if n.startswith("Signatures/")}
    for folder, name in sorted(folders.items()):
        short = folder[len(app):-1]
        try:
            meta = plist(folder + "Info.plist") if folder + "Info.plist" in infos else {}
            exe = binary(folder, str(meta.get("CFBundleExecutable") or name))
        except (Unread, struct.error, ValueError, plistlib.InvalidFileException) as exc:
            rep.unread.append(f"{short} ({exc})")
            continue
        if folder + "_CodeSignature/CodeResources" not in infos or not all(s["signed"] for s in exe.slices):
            unsigned.append(short)
        if any(s["cpu"] in ("x86_64", "i386") or s["platform"] == 7 for s in exe.slices):
            simulator.append(short)
        if listed_sdk(name):
            if not any(n.startswith(folder) and n.endswith("/PrivacyInfo.xcprivacy") for n in infos):
                no_manifest.append(short)
            if name.casefold() not in signatures:
                no_origin.append(short)
    for name, exe in binaries.items():
        if exe.imports(b"_OBJC_CLASS_$_UIWebView"):
            webview.append(name[len(app):])
    if main and any(s["cpu"] in ("x86_64", "i386") or s["platform"] == 7 for s in main.slices):
        simulator.insert(0, "the app binary")
    if unsigned:
        rep.add("critical", "APPLE-FRAMEWORK-UNSIGNED", "An embedded framework has no code signature",
                "Set the framework to Embed & Sign and export again. App Store Connect refuses an unsigned framework.", unsigned)
    if simulator:
        rep.add("critical", "APPLE-SIMULATOR-SLICE", "The app ships code for the simulator",
                "Use the device slice of the framework, or an xcframework. App Store Connect refuses simulator code (ITMS-90087).", simulator)
    if webview:
        rep.add("critical", "IONIC-UIWEBVIEW-DEPRECATED", "A binary uses UIWebView",
                "Update the library that uses it to a version with WKWebView. Apple refuses it (ITMS-90809).", webview)
    if no_manifest:
        rep.add("high", "APPLE-SDK-PRIVACY-MANIFEST-MISSING", "An SDK on Apple's list has no privacy manifest inside it",
                "Update the SDK. Its own maker must ship the manifest, and adding it to yours does not help (ITMS-91061). "
                "Apple requires it for a new app, and for an update that adds the SDK.", no_manifest)
    if no_origin:
        rep.notes.append("No SDK signature file was found for " + ", ".join(no_origin) + ". Apple asks for one only when a listed SDK is added as "
                         "a ready-made binary (ITMS-91065). If you build it from source, nothing is missing.")

    # Privacy manifests, all of them, and the APIs the app binary imports
    library = []
    validate, declared, root_manifest = manifest_checker(), set(), app + "PrivacyInfo.xcprivacy" in infos
    for name in sorted(infos):
        if not (name.startswith(app) and name.endswith("/PrivacyInfo.xcprivacy")):
            continue
        try:
            data = plist(name)
        except Exception:  # plistlib raises many types on a damaged file, and each one means the same here
            rep.add("critical", "APPLE-MANIFEST-UNREADABLE", "A privacy manifest in the app cannot be read", "Rebuild it with plutil or update the SDK.", [name[len(app):]])
            continue
        found = []
        validate(data, name[len(app):], found)
        if name == app + "PrivacyInfo.xcprivacy":
            for sev, ident, msg in found:
                rep.add(sev, ident, msg, "Correct this privacy manifest in the app target.")
        else:
            library += [msg for _, _, msg in found]
        if "/Frameworks/" not in name:
            for api in data.get("NSPrivacyAccessedAPITypes") or []:
                if isinstance(api, dict):
                    declared.add(api.get("NSPrivacyAccessedAPIType"))
    if library:
        # Apple's own swift-crypto ships such a manifest, so an app is not refused for it alone.
        rep.add("medium", "APPLE-SDK-PRIVACY-MANIFEST-INVALID", "A library ships a privacy manifest that does not follow Apple's format",
                "Update the library. If Apple names it in an email after the upload, its maker has to correct it.", library)
    if main:
        used = [c for c, symbols in REASON_APIS.items() if any(main.imports(s) for s in symbols)]
        missing = [c for c in used if c not in declared]
        if missing and not root_manifest:
            rep.add("critical", "APPLE-PRIVACY-MANIFEST-MISSING", "The app uses a required reason API and has no PrivacyInfo.xcprivacy at its top level",
                    "Add PrivacyInfo.xcprivacy to the app target and declare each category with its reason (ITMS-91053).", missing)
        elif missing:
            rep.add("high", "APPLE-REQUIRED-REASON-UNDECLARED", "The app binary uses a required reason API that no privacy manifest declares",
                    "Declare each category with its reason in PrivacyInfo.xcprivacy (ITMS-91053).", missing)
    rep.notes.append(f"Embedded frameworks. {len(folders)}.")


def audit(path, today=None):
    rep = Report(path)
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            if any(n.startswith("Payload/") for n in names):
                audit_ios(rep, zf)
            elif "BundleConfig.pb" in names or "AndroidManifest.xml" in names:
                audit_android(rep, zf, today or datetime.date.today())
            else:
                raise Unread("this is not an .ipa, .apk or .aab file")
    except Unread as exc:
        rep.unread.append(str(exc))
    except (OSError, EOFError, zipfile.BadZipFile, zlib.error, struct.error, IndexError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError, NotImplementedError, RecursionError, MemoryError, OverflowError,
            plistlib.InvalidFileException) as exc:
        # A damaged file fails in many ways. Each one is reported as not read and never as a pass.
        rep.unread.append(f"the rest of the file ({type(exc).__name__}. {exc})")
    rep.findings.sort(key=lambda f: RANK[f["severity"]])
    return rep


def clean(text):
    """One printable line. A name inside the file is not ours, so no control character reaches the terminal."""
    return "".join(c if c.isprintable() else "?" for c in str(text))


def show(rep):
    print("== Built App Audit ==")
    print(f"File. {clean(rep.path)}")
    if rep.kind:
        print(f"Kind. {rep.kind}")
    print("")
    for f in rep.findings:
        print(f"  {'[' + f['severity'].upper() + ']':<10} {f['id']}  {clean(f['title'])}")
        for w in f["where"][:5]:
            print(f"        file. {clean(w)}")
        if len(f["where"]) > 5:
            print(f"        file. and {len(f['where']) - 5} more")
        print(f"        fix. {clean(f['fix'])}")
    for n in rep.notes:
        print(f"Note. {clean(n)}")
    for u in rep.unread:
        print(f"Not read. {clean(u)}")
    print("")
    print(f"Summary. critical={rep.count('critical')} high={rep.count('high')} medium={rep.count('medium')}")
    if rep.count("critical"):
        print("BLOCKED. Fix each critical line above, build again, and audit the new file.")
    elif rep.unread:
        print("NOT CHECKED. A part of this file could not be read, so this is not a pass.")
    else:
        print("CLEAR. No critical finding in the built file. Run the guard on the source too.")


def main(argv):
    as_json = "--json" in argv
    paths = [a for a in argv if a != "--json"]
    if "-h" in paths or "--help" in paths:
        print(USAGE.strip())
        return 0
    unknown = [a for a in paths if a.startswith("-")]
    if unknown or not paths:
        print(f"artifact-audit. {'unknown option ' + unknown[0] if unknown else 'name an .ipa, .apk or .aab file'}.", file=sys.stderr)
        return 1
    reps = [audit(p) for p in paths]
    if as_json:
        print(json.dumps([{"file": r.path, "kind": r.kind, "findings": r.findings, "notes": r.notes, "not_read": r.unread} for r in reps], indent=2))
    else:
        for r in reps:
            show(r)
    if any(r.count("critical") for r in reps):
        return 2
    return 1 if any(r.unread for r in reps) else 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):  # a Windows code page cannot print every app name
        _stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main(sys.argv[1:]))
