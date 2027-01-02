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
import threading
import zipfile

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
    "APP_STORE_ARTIFACT_SECONDS sets how long it may take, 600 seconds unless you change it.\n"
    "\n"
    "Exit codes: 0 no critical finding, 1 a file could not be read in full, 2 a critical finding.\n"
)

PAGE = 0x4000
MAX_PART = 1 << 30  # a larger single part is reported as not read
MAX_SMALL = 64 << 20  # plists and program headers
MAX_MANIFEST = 8 << 20  # an Android manifest, which is rarely larger than 1 MB
MAX_NAME = 1024  # a longer path inside the archive does not install
MAX_TEXT = 512  # one name or value out of the file, as it is kept and printed
MAX_VERIFY = 1 << 30  # how much of the unpacked file is compared with its checksums
MAX_SECONDS = 600  # APP_STORE_ARTIFACT_SECONDS changes it. A slower file is reported as not read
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
# The same SDKs under the framework name their newer builds use.
LISTED.update({"hermesvm": "hermes", "absl": "Abseil", "dgcharts": "Charts"})

# The names Apple lists for each required reason API category that a binary imports by name (read 2027-01-01).
# developer.apple.com/documentation/bundleresources/app-privacy-configuration/nsprivacyaccessedapitypes/nsprivacyaccessedapitype
REASON_APIS = {
    "NSPrivacyAccessedAPICategoryUserDefaults": (b"_OBJC_CLASS_$_NSUserDefaults",),
    "NSPrivacyAccessedAPICategoryFileTimestamp": (
        b"_stat", b"_fstat", b"_fstatat", b"_lstat", b"_getattrlistbulk", b"_NSFileCreationDate", b"_NSFileModificationDate",
        b"_NSURLContentModificationDateKey", b"_NSURLCreationDateKey"),
    "NSPrivacyAccessedAPICategorySystemBootTime": (b"_mach_absolute_time",),
    "NSPrivacyAccessedAPICategoryDiskSpace": (
        b"_statfs", b"_statvfs", b"_fstatfs", b"_fstatvfs", b"_NSFileSystemFreeSize", b"_NSFileSystemSize",
        b"_NSURLVolumeAvailableCapacityKey", b"_NSURLVolumeAvailableCapacityForImportantUsageKey",
        b"_NSURLVolumeAvailableCapacityForOpportunisticUsageKey", b"_NSURLVolumeTotalCapacityKey"),
}
# Apple lists these under both file timestamp and disk space, so either one declares them.
EITHER_API = (b"_getattrlist", b"_fgetattrlist", b"_getattrlistat")
EITHER = {"NSPrivacyAccessedAPICategoryFileTimestamp", "NSPrivacyAccessedAPICategoryDiskSpace"}
# A class that asks the person for access, and the purpose strings of which one is enough.
PURPOSE = {
    b"_OBJC_CLASS_$_AVCaptureDevice": ("NSCameraUsageDescription", "NSMicrophoneUsageDescription"),
    b"_OBJC_CLASS_$_CLLocationManager": (
        "NSLocationWhenInUseUsageDescription", "NSLocationAlwaysAndWhenInUseUsageDescription", "NSLocationAlwaysUsageDescription"),
    b"_OBJC_CLASS_$_PHPhotoLibrary": ("NSPhotoLibraryUsageDescription", "NSPhotoLibraryAddUsageDescription"),
    b"_OBJC_CLASS_$_CNContactStore": ("NSContactsUsageDescription",),
}
SIMULATORS = (7, 8, 9, 12)  # the Mach-O platform numbers of the iOS, tvOS, watchOS and visionOS simulators

AND = "http://schemas.android.com/apk/res/android"
ATTR_IDS = {
    0x01010003: "name",
    0x0101000F: "debuggable",
    0x01010010: "exported",
    0x0101020C: "minSdkVersion",
    0x01010270: "targetSdkVersion",
    0x01010271: "maxSdkVersion",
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
# developer.android.com/develop/background-work/services/fgs/service-types, the bit and the permission suffix of each type
FGS_TYPES = {
    "dataSync": (1, "DATA_SYNC"), "mediaPlayback": (2, "MEDIA_PLAYBACK"), "phoneCall": (4, "PHONE_CALL"), "location": (8, "LOCATION"),
    "connectedDevice": (16, "CONNECTED_DEVICE"), "mediaProjection": (32, "MEDIA_PROJECTION"), "camera": (64, "CAMERA"),
    "microphone": (128, "MICROPHONE"), "health": (256, "HEALTH"), "remoteMessaging": (512, "REMOTE_MESSAGING"),
    "systemExempted": (1024, "SYSTEM_EXEMPTED"), "mediaProcessing": (8192, "MEDIA_PROCESSING"), "specialUse": (1 << 30, "SPECIAL_USE"),
}
RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


class Unread(Exception):
    """A part of the file that could not be read, so no verdict covers it."""


def word(value):
    """A plist value as text. A list or a dictionary in its place is no value, and printing one can take forever."""
    return str(value) if isinstance(value, (str, int, float)) else ""


class Report:
    def __init__(self, path):
        self.path, self.kind = path, ""
        self.findings, self.notes, self.unread = [], [], []

    def add(self, sev, ident, title, fix, where=()):
        self.findings.append({"severity": sev, "id": ident, "title": title, "fix": fix, "where": list(where)})

    def count(self, sev):
        return sum(f["severity"] == sev for f in self.findings)


# ----- the ZIP container -----
def check_names(rep, zf):
    """Report names and parts that a store may read in another way than this audit does."""
    infos = zf.infolist()
    if any(len(i.filename) > MAX_NAME for i in infos):
        raise Unread("the archive holds a file name that is too long")
    odd = [i.filename for i in infos if re.search(r"[\0-\x1f\x7f]", re.sub(r"(^|/)Icon\r\Z", "", i.orig_filename)) or (i.orig_filename.isascii() and i.orig_filename != i.filename) or i.filename.startswith("/") or chr(92) in i.orig_filename
           or any(p in ("", ".", "..") for p in i.filename.rstrip("/").split("/"))]
    if odd:
        rep.unread.append(f"{len(odd)} file name(s) that can mean another file, such as {odd[0]}")
    if any(i.flag_bits & 1 for i in infos):
        rep.unread.append("an encrypted part of the file")
    if any(i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) for i in infos):
        raise Unread("the archive uses a compression that the stores do not accept")


def check_sums(rep, zf):
    """Read every part once, so a damaged one is never a pass. zipfile compares the checksum at the end of a part."""
    left = MAX_VERIFY
    for info in zf.infolist():
        if info.flag_bits & 1:
            continue
        try:
            with zf.open(info) as fh:
                while left > 0:
                    got = len(fh.read(1 << 20))
                    left -= got
                    if not got:
                        break
        except Exception as exc:  # a damaged part fails in many ways
            rep.unread.append(f"{info.filename} ({type(exc).__name__})")
        if left <= 0:
            rep.notes.append("The file is large, so only its first GB was compared with its checksums.")
            return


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
        self.name, self.attrs, self.kids, self.ranks = name, {}, [], {}

    def walk(self, *names):
        for kid in self.kids:
            if not names or kid.name in names:
                yield kid
            yield from kid.walk(*names)

    def get(self, name):
        return self.attrs.get(name)

    def put(self, name, value, rank):
        """Android finds an attribute by its resource ID (2), then by its namespace (1). A bare name is 0. The first of the best wins."""
        if rank > self.ranks.get(name, -1):
            self.attrs[name], self.ranks[name] = value, rank


def _utf8_len(data, at):
    n = data[at]
    if n & 0x80:
        return ((n & 0x7F) << 8) | data[at + 1], at + 2
    return n, at + 1


def _string_pool(data, at):
    header, _, count, _, flags, start, _ = struct.unpack_from("<HIIIIII", data, at + 2)
    out, room = [], 2 * len(data)
    for i in range(count):
        p = at + start + struct.unpack_from("<I", data, at + header + 4 * i)[0]
        if flags & 0x100:
            _, p = _utf8_len(data, p)
            n, p = _utf8_len(data, p)
            out.append(data[p:p + n].decode("utf-8", "replace")[:MAX_TEXT])
        else:
            n = struct.unpack_from("<H", data, p)[0]
            p += 2
            if n & 0x8000:
                n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", data, p)[0]
                p += 2
            out.append(data[p:p + 2 * n].decode("utf-16-le", "replace")[:MAX_TEXT])
        room -= n
        if room < 0:
            raise Unread("AndroidManifest.xml holds strings that overlap")
    return out


def parse_axml(data):
    if len(data) < 8 or struct.unpack_from("<H", data)[0] != 0x0003:
        raise Unread("AndroidManifest.xml is not binary Android XML")
    strings, ids, stack, root = [], [], [Node("")], None
    at, end = struct.unpack_from("<H", data, 2)[0], struct.unpack_from("<I", data, 4)[0]
    if end > len(data):
        raise Unread("AndroidManifest.xml is cut off")

    def text(i):
        return strings[i] if 0 <= i < len(strings) else ""

    while at + 8 <= end:
        kind, head, size = struct.unpack_from("<HHI", data, at)
        if size < 8 or at + size > end:
            raise Unread("AndroidManifest.xml is cut off")
        if (kind == 0x0001 and strings) or (kind == 0x0180 and ids):
            raise Unread("AndroidManifest.xml holds two lists of names")
        if kind == 0x0001:
            strings = _string_pool(data, at)
        elif kind == 0x0180:
            ids = struct.unpack_from(f"<{(size - head) // 4}I", data, at + head)
        elif kind == 0x0102:
            _, name, a_start, a_size, a_count = struct.unpack_from("<iiHHH", data, at + head)
            node = Node(text(name))
            if a_count and (a_size < 20 or head + a_start + a_count * a_size > size):
                raise Unread("AndroidManifest.xml has a damaged element")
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
                rank = 2 if known else int(text(a_ns) == AND)
                if rank or a_ns < 0:
                    node.put(key, val, rank)
            stack[-1].kids.append(node)
            root = root or node
            stack.append(node)
        elif kind == 0x0103 and len(stack) > 1:
            stack.pop()
        at += size
    if root is None:
        raise Unread("AndroidManifest.xml holds no element")
    if len(stack) != 1:
        raise Unread("AndroidManifest.xml is cut off")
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


def _compiled(item):
    """The value in a compiled attribute, which the store reads before its text. None for a kind this audit does not use."""
    for num, prim in _fields(item):
        if num == 1:
            return "@"  # a reference to a resource
        if num in (2, 3):
            return _text(dict(_fields(prim)).get(1, b""))
        if num == 7:
            for n, v in _fields(prim):
                if n == 8:
                    return "true" if v else "false"
                if n in (6, 7):
                    return str(v)
    return None


def _text(raw):
    return bytes(raw[:4 * MAX_TEXT]).decode("utf-8", "replace")[:MAX_TEXT]


def parse_proto_xml(data, depth=0):
    if depth > 200:
        raise Unread("the bundle manifest is nested too deeply")
    data = memoryview(data)  # a slice of it copies nothing
    for num, val in _fields(data):
        if num != 1:
            continue
        node = Node("")
        for n, v in _fields(val):
            if n == 3:
                node.name = _text(v)
            elif n == 4:
                a = dict(_fields(v))
                ns, name = _text(a.get(1, b"")), _text(a.get(2, b""))
                known = ATTR_IDS.get(a.get(5))
                if known or ns in ("", AND):
                    value = _compiled(a[6]) if 6 in a else None
                    node.put(known or name, value or _text(a.get(3, b"")) or ("@" if 6 in a else ""), 2 if known else int(ns == AND))
            elif n == 5:
                kid = parse_proto_xml(v, depth + 1)
                if kid is not None:
                    node.kids.append(kid)
        return node
    return None


def number(text):
    return int(text) if text and re.fullmatch(r"[0-9]{1,18}", text) else None


def is_true(value):
    """Android reads a number other than 0 as true, and the texts true and TRUE."""
    return value in ("true", "TRUE") or bool(value and re.fullmatch(r"-?0*[1-9][0-9]*", value))


def fgs_permissions(value):
    """The type permissions one android:foregroundServiceType value needs, written as names or as a number."""
    bits = int(value, 0) if re.fullmatch(r"0[xX][0-9a-fA-F]+|[1-9]\d*", value) else 0
    names = value.split("|")
    return {P + "FOREGROUND_SERVICE_" + perm for name, (bit, perm) in FGS_TYPES.items() if bits & bit or name in names}


def check_manifest(rep, man):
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
        tv = {k.get("name") for k in man.kids if k.name == "uses-feature"} & {"android.software.leanback", "android.hardware.type.television"}
        if tv and not form and target >= 34:
            rep.notes.append("The manifest names a TV feature. If this file is for Android TV only, its floor is API 34.")
    for name, ident, title, fix in (
        ("debuggable", "ANDROID-DEBUGGABLE-RELEASE", "The merged manifest marks the app debuggable",
         "Build the release variant and remove android:debuggable. Play Console refuses a debuggable file."),
        ("testOnly", "ANDROID-TEST-ONLY-BUILD", "The merged manifest marks the app testOnly",
         "Build with Gradle's release task and not with the Run button in Android Studio. A testOnly app cannot be installed from Play."),
    ):
        value = app.get(name)
        if is_true(value):
            rep.add("critical", ident, title, fix)
        elif value and value.startswith("@"):
            rep.unread.append(f"android:{name} (it is set through a resource, so check its value by hand)")
    perms = {k.get("name") for k in man.kids if k.name.startswith("uses-permission")}
    for names, sev, ident, label, fix in SENSITIVE:
        hit = sorted(perms & set(names))
        if hit:
            rep.add(sev, ident, f"{label} is in the merged manifest", fix + " A library can add a permission that your own manifest never names.", hit)
    unset, no_perm, no_type = [], [], []
    for c in app.walk("activity", "activity-alias", "service", "receiver"):
        if c.get("exported") is None and any(k.name == "intent-filter" for k in c.kids):
            unset.append(f"{c.name} {c.get('name') or '?'}")
        if c.name == "service" and c.get("foregroundServiceType") and P + "FOREGROUND_SERVICE" not in perms:
            no_perm.append(f"service {c.get('name') or '?'}")
        if c.name == "service":
            lacks = sorted(fgs_permissions(c.get("foregroundServiceType") or "") - perms)
            no_type += [f"service {c.get('name') or '?'} needs {perm}" for perm in lacks]
    if unset and target is not None and target >= 31:
        rep.add("critical", "ANDROID-EXPORTED-MISSING", "A component with an intent filter does not set android:exported",
                "Set android:exported on each one. Android 12 and later refuse to install the app without it.", unset)
    if no_perm and target is not None and target >= 28:
        rep.add("high", "ANDROID-FGS-PERMISSION-MISSING", "A foreground service has no FOREGROUND_SERVICE permission",
                "Declare android.permission.FOREGROUND_SERVICE and the permission for its type. Without it, starting the service throws a SecurityException.", no_perm)
    if no_type and target is not None and target >= 34:
        rep.add("high", "ANDROID-FGS-PERMISSION-MISSING", "A foreground service has no permission for its type",
                "Declare the permission for each type and the same type in Play Console. Without it, starting the service throws a SecurityException.", no_type)
    if perms:
        rep.notes.append(f"Permissions in the merged manifest. {len(perms)}. Compare them with your Data safety form and your declarations in Play Console.")
    return target


# ----- native libraries -----
def elf_problem(zf, info):
    """(LOAD is not 16 KB aligned, RELRO ends inside a shared page) for one 64-bit library, None for a 32-bit file."""
    size = 4096
    head = part_head(zf, info, size)
    if len(head) < 64 or head[:4] != b"\x7fELF":
        raise Unread(f"{info.filename} is not a native library")
    if head[4] != 2:
        return None
    order = "<" if head[5] == 1 else ">"
    table, entry, count = struct.unpack_from(order + "Q", head, 32)[0], *struct.unpack_from(order + "HH", head, 54)
    need = table + entry * count
    if entry < 56 or not 0 < count <= 1024 or need > min(info.file_size, MAX_SMALL):
        raise Unread(f"{info.filename} has a damaged program header")
    if need > size:
        head = part_head(zf, info, need)
    loads, relro = [], []
    for i in range(count):
        kind, flags, _, vaddr, _, _, memsz, align = struct.unpack_from(order + "IIQQQQQQ", head, table + i * entry)
        if kind == 1:
            loads.append((vaddr, memsz, align, flags & 2))
        elif kind == 0x6474E552:
            relro.append((vaddr, memsz))
    if not loads:
        raise Unread(f"{info.filename} has no loaded segment")
    shared = False
    for vaddr, memsz in relro:
        stop = vaddr + memsz
        page_end = -(-stop // PAGE) * PAGE
        if any(writable and max(v, stop) < min(v + m, page_end) for v, m, _, writable in loads):
            shared = True
    return any(a < PAGE or a % PAGE for _, _, a, _ in loads), shared


def check_native(rep, zf, infos, target, today, bundle, max_sdk):
    abis, bad_load, bad_relro, bad_zip, narrow_files = {}, [], [], [], []
    with open(rep.path, "rb") as raw:
        for info in infos:
            m = re.search(r"(?:^|/)lib/([^/]+)/[^/]+\.so\Z", info.filename)
            if not m:
                continue
            if m.group(1) not in ("arm64-v8a", "x86_64"):
                abis.setdefault(m.group(1), []).append(info.filename)
                continue
            try:
                problem = elf_problem(zf, info)
                if problem is None:
                    narrow_files.append(info.filename)
                    continue
                abis.setdefault(m.group(1), []).append(info.filename)
                load, relro = problem
                if load:
                    bad_load.append(info.filename)
                elif relro:
                    bad_relro.append(info.filename)
                if not bundle and info.compress_type == zipfile.ZIP_STORED and data_offset(raw, info) % PAGE:
                    bad_zip.append(info.filename)
            except Unread as exc:
                abis.setdefault(m.group(1), []).append(info.filename)
                rep.unread.append(str(exc))
    if narrow_files:
        # Some apps ship a 32-bit helper program under a .so name on purpose, such as the loader of proot.
        rep.notes.append(f"32-bit file in a 64-bit library folder. A 64-bit app cannot load it as a library. {', '.join(narrow_files[:5])}" + (f" and {len(narrow_files) - 5} more" if len(narrow_files) > 5 else ""))
    for narrow, wide in (("armeabi-v7a", "arm64-v8a"), ("armeabi", "arm64-v8a"), ("x86", "x86_64")):
        if narrow in abis and wide not in abis and not (max_sdk and max_sdk <= 27):
            rep.add("critical" if bundle else "high", "ANDROID-64BIT-ABI-MISSING", f"Native libraries ship for {narrow} and not for {wide}",
                    f"Build every native library for {wide} too. Play requires a 64-bit version of each one."
                    + ("" if bundle else f" If you upload one APK per CPU type, the {wide} APK must be in the same release."), abis[narrow])
    if target is not None and target < 35:
        return  # the rule covers apps that target Android 15 and higher
    sev = "critical" if today >= SIXTEEN_KB_ENFORCED else "high"
    when = "Google requires it of new apps since 1 November 2025, and releases no update without it from 1 February 2027."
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
    """(certificate bytes, signature scheme IDs) from the JAR signature files and the APK signing block."""
    out, schemes = b"", set()
    for info in zf.infolist():
        if re.fullmatch(r"META-INF/[^/]+\.(RSA|DSA|EC)", info.filename, re.I):
            data = part(zf, info, 1 << 20)
            if info.filename.rsplit(".", 1)[0] + ".SF" not in zf.NameToInfo:
                continue  # left over from a library, it signs nothing
            # A PKCS #7 signature names its own type near the start.
            if data[:1] != b"0" or bytes.fromhex("2a864886f70d010702") not in data[:32]:
                raise Unread(f"{info.filename} is not a signature")
            if len(out) > MAX_SMALL:
                raise Unread("the signature files are too large")
            out += data
    fh.seek(0, os.SEEK_END)
    start = zf.start_dir
    if start >= 32:
        fh.seek(start - 24)
        tail = fh.read(24)
        if tail[8:] == b"APK Sig Block 42":
            size = struct.unpack("<Q", tail[:8])[0]
            if not 24 <= size <= min(start - 8, MAX_SMALL):
                raise Unread("the APK signing block is damaged or too large")
            fh.seek(start - size)
            block, at = fh.read(size - 24), 0
            out += block
            while at + 12 <= len(block):
                length, ident = struct.unpack_from("<QI", block, at)
                schemes.add(ident)
                at += 8 + length
    return out, schemes


def check_signing(rep, zf, bundle, target):
    with open(rep.path, "rb") as fh:
        blob, schemes = signing_bytes(fh, zf)
    if not blob:
        rep.add("high", "ANDROID-ARTIFACT-UNSIGNED", "The file is not signed",
                "Sign it with your upload key. Play Console refuses an unsigned file. If a later step signs it, audit the signed file.")
    elif b"Android Debug" in blob or "Android Debug".encode("utf-16-be") in blob:
        rep.add("critical", "ANDROID-DEBUG-CERTIFICATE", "The file is signed with the Android debug certificate",
                "Sign the release build with your upload key. Play Console refuses a file signed in debug mode.")
    if blob and not bundle and target is not None and target >= 30 and not schemes & {0x7109871A, 0xF05368C0, 0x1B93AD61}:
        rep.add("critical", "ANDROID-SIGNATURE-V1-ONLY", "The APK is signed only with the old v1 scheme",
                "Sign it with apksigner, which adds the v2 and v3 signatures. Android 11 and later refuse to install an APK that targets API 30 or higher without one.")


def add_modules(rep, zf, names, root):
    """Play builds one app from every module of a bundle, so what a feature module declares counts as the app's own."""
    app = next((k for k in root.kids if k.name == "application"), None)
    for name in sorted(names):
        if not re.fullmatch(r"(?!base/)[^/]+/manifest/AndroidManifest\.xml", name):
            continue
        try:
            extra = parse_proto_xml(part(zf, names[name], MAX_MANIFEST))
            if extra is None or extra.name != "manifest":
                raise Unread("it does not start with a manifest element")
        except Exception as exc:  # a damaged manifest fails in many ways
            rep.unread.append(f"{name} ({exc})")
            continue
        root.kids += [k for k in extra.kids if k.name.startswith("uses-permission")]
        for inner in (k for k in extra.kids if k.name == "application" and app is not None):
            app.kids += inner.kids
            for key in ("debuggable", "testOnly"):
                if is_true(inner.get(key)):
                    app.attrs[key] = "true"


def audit_android(rep, zf, today, bundle):
    infos = zf.infolist()
    names = {i.filename: i for i in infos}
    rep.kind = "Android App Bundle" if bundle else "Android APK"
    man = names.get("base/manifest/AndroidManifest.xml" if bundle else "AndroidManifest.xml")
    if man is None:
        raise Unread("no AndroidManifest.xml was found in the file")
    data = part(zf, man, MAX_MANIFEST)
    root = parse_proto_xml(data) if bundle else parse_axml(data)
    if root is None or root.name != "manifest":
        raise Unread("AndroidManifest.xml does not start with a manifest element")
    if bundle:
        add_modules(rep, zf, names, root)
    for name in ("uses-sdk", "application"):
        if sum(k.name == name for k in root.kids) > 1:
            raise Unread(f"AndroidManifest.xml holds more than one {name} element")
    target = check_manifest(rep, root)
    sdk = next((k for k in root.kids if k.name == "uses-sdk"), Node("uses-sdk"))
    check_native(rep, zf, infos, target, today, bundle, number(sdk.get("maxSdkVersion")))
    check_signing(rep, zf, bundle, target)
    if bundle:
        opts = [v for n, v in _fields(part(zf, names["BundleConfig.pb"])) if n == 2]
        native = [v for o in opts for n, v in _fields(o) if n == 2]
        setting = dict(f for o in native for f in _fields(o))  # 1 is enabled, 2 is the alignment
        wide = [n for n in names if re.search(r"/lib/(arm64-v8a|x86_64)/[^/]+\.so\Z", n)]
        if setting.get(1) and setting.get(2, 0) in (0, 1) and wide and target is not None and target >= 35:
            rep.add("high", "ANDROID-16KB-ZIP-ALIGNMENT", "The bundle asks Play to build APKs with libraries aligned to 4 KB",
                    "Build with Android Gradle Plugin 8.5.1 or later, which asks for 16 KB.")
    else:
        table = names.get("resources.arsc")
        if table is not None and target is not None and target >= 30:
            with open(rep.path, "rb") as fh:
                off = data_offset(fh, table)
            if table.compress_type != zipfile.ZIP_STORED or off % 4:
                rep.add("critical", "ANDROID-RESOURCES-ARSC-ALIGNMENT", "resources.arsc is compressed or not aligned to 4 bytes",
                        "Store resources.arsc uncompressed, run zipalign -P 16 4, then sign. Android 11 and later refuse to install it.")


# ----- iOS -----
class MachO:
    """The parts of one Mach-O file this audit needs. A fat file gives one slice per CPU type."""

    CPUS = {0x0100000C: "arm64", 0x01000007: "x86_64", 12: "armv7", 7: "i386", 0x0200000C: "arm64_32"}

    def __init__(self, data, name):
        self.slices, self.data = [], data
        magic = data[:4]
        if magic in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
            wide = magic[3] == 0xBF
            count = struct.unpack_from(">I", data, 4)[0]
            if count > 32:
                raise Unread(f"{name} is not an app binary")
            spans = []
            for i in range(count):
                if wide:
                    _, _, off, size = struct.unpack_from(">IIQQ", data, 8 + 32 * i)
                else:
                    _, _, off, size = struct.unpack_from(">IIII", data, 8 + 20 * i)
                if any(off < stop and start < off + size for start, stop in spans):
                    raise Unread(f"{name} holds CPU types that overlap")
                spans.append((off, off + size))
                self._slice(data, off, size, name)
        else:
            self._slice(data, 0, len(data), name)
        if not self.slices:
            raise Unread(f"{name} holds no code")
        # Xcode 27.2 leaves a library like this in place of a static framework, whose code is in the app itself.
        self.stub = all(s["kind"] == 6 and not s["names"] for s in self.slices)
        if not self.stub and not all(s["names"] for s in self.slices):
            raise Unread(f"{name} has no symbol table")

    def _slice(self, data, base, size, name):
        magic = data[base:base + 4]
        if magic not in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe") or base + size > len(data):
            raise Unread(f"{name} is not an app binary")
        cpu, _, kind, count = struct.unpack_from("<IIII", data, base + 4)
        at = base + (32 if magic[0] == 0xCF else 28)
        out = {"cpu": self.CPUS.get(cpu, hex(cpu)), "kind": kind, "signed": False, "platforms": set(), "names": [], "entitlements": {}}
        for _ in range(count):
            cmd, length = struct.unpack_from("<II", data, at)
            if length < 8 or at + length > base + size:
                raise Unread(f"{name} has a damaged header")
            if cmd in (0x02, 0x1D):  # the symbol names and the signature
                off, n = struct.unpack_from("<II", data, at + (16 if cmd == 0x02 else 8))
                if off + n > size:
                    raise Unread(f"{name} is cut off")
            if cmd == 0x02:
                self._names(out, data, base + off, n)
            elif cmd == 0x80000034:  # what the loader binds, which a changed symbol table cannot hide
                off, n = struct.unpack_from("<II", data, at + 8)
                _, _, _, text, wanted, _, packed = struct.unpack_from("<7I", data, base + off)
                if packed or off + n > size or text > n:
                    raise Unread(f"{name} has import names this audit cannot read")
                if wanted:
                    self._names(out, data, base + off + text, n - text)
            elif cmd in (0x22, 0x80000022):  # the same in the older format, as three lists
                for off, n in struct.iter_unpack("<II", data[at + 16:at + 40]):
                    if off + n > size:
                        raise Unread(f"{name} is cut off")
                    self._names(out, data, base + off, n)
            elif cmd == 0x32:
                out["platforms"].add(struct.unpack_from("<I", data, at + 8)[0])
            elif cmd == 0x1D:
                out["signed"] = True
                out["entitlements"] = self._entitlements(data[base + off:base + off + n], name)
            at += length
        self.slices.append(out)

    @staticmethod
    def _names(out, data, start, n):
        if re.compile(rb"[^\0 ]").search(data, start, start + n):
            out["names"].append((start, start + n))

    @staticmethod
    def _entitlements(blob, name):
        """The entitlements in a code signature. A signature without a code directory signs nothing."""
        out, real = {}, False
        count = struct.unpack_from(">I", blob, 8)[0] if len(blob) >= 12 else 0
        if not 0 < count <= 1024 or struct.unpack_from(">I", blob)[0] != 0xFADE0CC0:
            raise Unread(f"{name} has a damaged signature")
        for i in range(count):
            slot, off = struct.unpack_from(">II", blob, 12 + 8 * i)
            magic, size = struct.unpack_from(">II", blob, off)
            real = real or magic == 0xFADE0C02
            if magic == 0xFADE7171:
                if slot != 5 or out:
                    raise Unread(f"{name} has more than one set of entitlements")
                out = plistlib.loads(blob[off + 8:off + size])
        if not real:
            raise Unread(f"{name} has a damaged signature")
        return out

    def imports(self, symbol):
        whole = symbol + b"\0"
        for start, stop in (part for s in self.slices for part in s["names"]):
            at = self.data.find(whole, start, stop)
            while at >= 0:
                # A name starts after a zero byte, or after the 0x40 code of the older import lists.
                if at == start or self.data[at - 1] == 0 or self.data[at - 1] >> 4 == 4:
                    return True
                at = self.data.find(whole, at + 1, stop)
            if self.data.endswith(b"\0" + symbol, start, stop):
                return True
        return False


def manifest_checker():
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "validate-privacy-manifest.py")
    spec = importlib.util.spec_from_file_location("validate_privacy_manifest", here)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._validate


def listed_sdk(name):
    return LISTED.get(name.casefold())


def reasons_missing(exe, declared):
    """The required reason categories this binary uses and no manifest in `declared` names."""
    used = {c for c, names in REASON_APIS.items() if any(exe.imports(n) for n in names)}
    lacks = used - declared
    if not EITHER & (used | declared) and any(exe.imports(n) for n in EITHER_API):
        lacks.add("NSPrivacyAccessedAPICategoryFileTimestamp")
    return sorted(lacks)


def simulator_code(exe):
    return any(s["cpu"] in ("x86_64", "i386") or s["platforms"] & set(SIMULATORS) for s in exe.slices)


def holds_code(zf, info):
    """True for a Mach-O file. A Java class starts like a fat one, with a version where the small number of CPU types sits."""
    head = part_head(zf, info, 8) if info.file_size >= 8 else b""
    if head[:4] in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
        at = struct.unpack(">I", part_head(zf, info, 20)[16:])[0] if head[3] == 0xBE and info.file_size >= 20 else 0
        if at < 1 << 20 and part_head(zf, info, at + 7)[at:] == b"!<arch>":
            return False  # a static library for several CPU types, which nothing can load
        return struct.unpack(">I", head[4:])[0] <= 32
    return head[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe")


def weigh(data):
    """Refuse a property list that refers to the same long text again and again, so it grows far past its file size."""
    stack, room = [data], MAX_SMALL
    while stack:
        item = stack.pop()
        room -= 64 + (len(item) if isinstance(item, (str, bytes)) else 0)
        if room < 0:
            raise Unread("a property list grows too large")
        if isinstance(item, dict):
            stack += list(item) + list(item.values())
        elif isinstance(item, (list, tuple)):
            stack += item


def audit_ios(rep, zf):
    rep.kind = "iOS app"
    infos = {i.filename: i for i in zf.infolist()}
    apps = sorted({m.group(0) for m in (re.match(r"Payload/[^/]+\.app/", n) for n in infos) if m})
    if len(apps) != 1:
        raise Unread(f"Payload holds {len(apps)} apps, and one is expected")
    app = apps[0]
    hits = {}  # finding key to the bundles it was found in

    def hit(key, where):
        hits.setdefault(key, []).append(where)

    def short(name):
        return name[len(app):].rstrip("/") or "the app"

    def plist(name):
        data = plistlib.loads(part(zf, infos[name]))
        if not isinstance(data, dict):
            raise Unread(f"{name} is not a property list with keys")
        weigh(data)
        return data

    # The app, and every extension, App Clip, watch app and framework in it. Each file belongs to the innermost one.
    def owner(name):
        m = re.match(r".*\.(?:app|appex|framework)/", name, re.S)
        return m.group(0) if m else app

    inside = {}
    for n in infos:
        if n.startswith(app):
            inside.setdefault(owner(n), []).append(n)
    for folder in list(inside):
        parent = owner(folder[:-1])
        while parent not in inside:
            inside[parent] = []
            parent = owner(parent[:-1])
    if app + "Info.plist" not in infos:
        raise Unread("no Info.plist was found in the app")

    plists, binaries, static = {}, {}, set()
    for folder in sorted(inside):
        is_framework = folder.endswith(".framework/")
        try:
            plists[folder] = plist(folder + "Info.plist") if folder + "Info.plist" in infos else {}
        except Exception as exc:  # plistlib raises many types on a damaged file, and each one means the same here
            if folder == app:
                raise
            rep.unread.append(f"{short(folder)} ({type(exc).__name__})")
            continue
        exe = folder + (word(plists[folder].get("CFBundleExecutable")) or folder.split("/")[-2].rsplit(".", 1)[0])
        if exe not in infos and is_framework:
            static.add(folder)  # Xcode 15 and later link a static framework into the app and leave its binary out
            continue
        try:
            if exe not in infos:
                raise Unread("its binary is missing")
            binaries[folder] = MachO(part(zf, infos[exe], MAX_PART), exe[len(app):])
            if binaries[folder].stub:
                if not is_framework:
                    raise Unread("its binary holds no code")
                static.add(folder)
        except Exception as exc:
            rep.unread.append("the app binary" + f" ({exc})" if folder == app else f"{short(folder)} ({exc})")
    main, info = binaries.get(app), plists[app]
    # Code that no Info.plist names, such as a loose library or a helper program
    known = {f + (word(plists[f].get("CFBundleExecutable")) or f.split("/")[-2].rsplit(".", 1)[0]) for f in plists}
    for n in sorted(infos):
        if not n.startswith(app) or n in known or infos[n].flag_bits & 1:
            continue
        try:
            if not holds_code(zf, infos[n]):
                continue
            if owner(n) in static:
                static.discard(owner(n))
                rep.unread.append(f"{short(owner(n))} (its Info.plist names a binary that is not there, and {n.split('/')[-1]} holds code)")
            exe = MachO(part(zf, infos[n], MAX_PART), n[len(app):])
            if simulator_code(exe):
                hit("sim-code", short(n))
            if exe.imports(b"_OBJC_CLASS_$_UIWebView"):
                hit("webview", short(n))
        except Exception as exc:  # as above, a damaged file fails in many ways
            rep.unread.append(f"{short(n)} ({exc})")

    # Built with the right SDK, for a device
    old_sdk = "the app"
    for folder, data in plists.items():
        if folder.endswith(".framework/") or not data:
            continue
        platform = word(data.get("DTPlatformName"))
        sdk = re.match(r"[a-z]+(\d+)", word(data.get("DTSDKName")))
        if "simulator" in platform:
            hit("sim-build", short(folder))
        if sdk is None:
            if folder == app:
                rep.unread.append("the SDK version in Info.plist (DTSDKName)")
        elif int(sdk.group(1)) < IOS_SDK_FLOOR and platform != "macosx":
            old_sdk = str(data["DTSDKName"])
            hit("old-sdk", f"{short(folder)}, {old_sdk}")
        for k, v in sorted(data.items()):
            if k.startswith("NS") and k.endswith("UsageDescription") and (not isinstance(v, str) or not v.strip() or "$(" in v):
                hit("blank", k if folder == app else f"{k} in {short(folder)}")
    if "sim-build" in hits:
        rep.add("critical", "APPLE-SIMULATOR-BUILD", "The app was built for the simulator",
                "Archive for Any iOS Device and export again. App Store Connect accepts only a device build.", hits["sim-build"])
    if "old-sdk" in hits:
        rep.add("critical", "APPLE-SDK-TOO-OLD", f"The app was built with {old_sdk}, and Apple requires the version 26 SDK since 28 April 2026",
                "Archive with Xcode 26 or later. This is the SDK, not the minimum iOS version your app supports.", hits["old-sdk"])
    low = re.match(r"(\d+)", word(info.get("MinimumOSVersion")))
    if low and int(low.group(1)) < 13 and not re.match("appletv|watch|xr|macosx", word(info.get("DTPlatformName"))):
        rep.add("critical", "APPLE-MIN-DEPLOYMENT-TARGET-IOS13", f"The app supports iOS {info['MinimumOSVersion']}, below iOS 13",
                "Raise IPHONEOS_DEPLOYMENT_TARGET to 13.0 or later. App Store Connect requires it since 9 September 2026.")
    if "ITSAppUsesNonExemptEncryption" not in info:
        rep.add("high", "APPLE-EXPORT-COMPLIANCE-MISSING", "ITSAppUsesNonExemptEncryption is not in the built Info.plist",
                "Set it in Info.plist, or the build waits in Missing Compliance.")
    if "blank" in hits:
        rep.add("critical", "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION", "A purpose string is empty or still holds a build variable in the built app",
                "Write the reason a person sees in the permission prompt, and check that the build fills in every variable.", hits["blank"])
    asks = []
    for symbol, keys in PURPOSE.items():
        users = [short(f) for f, exe in binaries.items() if exe.imports(symbol)]
        if users and not any(k in info for k in keys):
            asks += [f"{' or '.join(keys[:2])}, used by {u}" for u in users[:2]]
    if asks:
        rep.add("high", "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION", "Code in the app can ask for access that has no purpose string",
                "Add the key with a clear reason, or remove the library that uses it. App Store Connect looks at libraries too.", asks)

    # Signed for the App Store
    signed = not main or all(s["signed"] for s in main.slices)
    if not signed:
        rep.add("high", "APPLE-APP-UNSIGNED", "The app is not signed",
                "Archive it and export with the App Store Connect method. If a later step signs it, audit the signed file.")
    why = []
    for folder, data in plists.items():
        if folder.endswith(".framework/"):
            continue
        profile, name = {}, "" if folder == app else f" in {short(folder)}"
        if folder + "embedded.mobileprovision" in infos:
            raw = part(zf, infos[folder + "embedded.mobileprovision"])
            start = raw.find(b"<?xml")
            stop = raw.find(b"</plist>", start)
            if 0 <= start < stop and raw.find(b"</plist>", stop + 1) < 0:
                profile = plistlib.loads(raw[start:stop + 8])
            else:
                rep.unread.append("the provisioning profile" + name)
        elif folder == app and signed and main:
            rep.notes.append("The app is signed and holds no provisioning profile. App Store Connect expects one in an export for the App Store.")
        ents = [profile.get("Entitlements") or {}] + [s["entitlements"] for s in (binaries[folder].slices if folder in binaries else [])]
        if any(e.get("get-task-allow") is True for e in ents):
            why.append("get-task-allow is true, so a debugger can attach" + name)
        if profile.get("ProvisionedDevices"):
            why.append("the profile lists test devices" + name)
        if profile.get("ProvisionsAllDevices"):
            why.append("the profile is for enterprise distribution" + name)
    if why:
        rep.add("critical", "APPLE-NOT-APP-STORE-SIGNED", "The app is not signed for the App Store",
                "Export the archive again with the App Store Connect method. Ignore this for a file you do not upload to App Store Connect.", why)

    # Code in a place App Store Connect does not take
    for folder in inside:
        if folder.endswith(".framework/"):
            outer = owner(folder[:-1])
            watch = word(plists.get(outer, {}).get("DTPlatformName")).startswith("watch")
            if outer.endswith(".framework/") or (outer.endswith(".appex/") and not watch):
                hit("nested", short(folder))
    if "nested" in hits:
        rep.add("critical", "APPLE-NESTED-FRAMEWORK", "A framework sits inside another framework or an app extension",
                "Embed each framework in the app target only. In the inner target, set Embed to Do Not Embed.", sorted(hits["nested"]))
    loose = sorted(short(n) for n in infos if n.startswith(app) and n.endswith(".dylib") and not n.split("/")[-1].startswith("libswift"))
    if loose:
        rep.add("high", "APPLE-NESTED-FRAMEWORK", "The app ships a loose dynamic library",
                "Put it in a framework. Apple supports no standalone .dylib on iOS, apart from its own Swift libraries.", loose)

    # Frameworks, and what every binary holds
    signatures = {n.split("/")[-1].split(".")[0].casefold() for n in infos if n.startswith("Signatures/")}
    no_origin = []
    for folder, exe in binaries.items():
        if simulator_code(exe):
            hit("sim-code", "the app binary" if folder == app else short(folder))
        if exe.imports(b"_OBJC_CLASS_$_UIWebView"):
            hit("webview", short(folder))
        if folder.endswith(".framework/") and signed:
            if folder + "_CodeSignature/CodeResources" not in infos or not all(s["signed"] for s in exe.slices):
                hit("unsigned", short(folder))
    for folder in inside:
        name = folder.split("/")[-2].rsplit(".", 1)[0]
        if folder.endswith(".framework/") and listed_sdk(name):
            if not any(n.endswith("/PrivacyInfo.xcprivacy") for n in inside[folder]):
                hit("no-manifest", short(folder))
            if name.casefold() not in signatures:
                no_origin.append(short(folder))
    for key, ident, title, fix in (
        ("unsigned", "APPLE-FRAMEWORK-UNSIGNED", "An embedded framework has no code signature",
         "Set the framework to Embed & Sign and export again. App Store Connect refuses an unsigned framework."),
        ("sim-code", "APPLE-SIMULATOR-SLICE", "The app ships code for the simulator",
         "Use the device slice of the framework, or an xcframework. App Store Connect refuses simulator code (ITMS-90087)."),
        ("webview", "IONIC-UIWEBVIEW-DEPRECATED", "A binary uses UIWebView",
         "Update the library that uses it to a version with WKWebView. Apple refuses it (ITMS-90809)."),
    ):
        if key in hits:
            rep.add("critical", ident, title, fix, hits[key])
    if "no-manifest" in hits:
        rep.add("high", "APPLE-SDK-PRIVACY-MANIFEST-MISSING", "An SDK on Apple's list has no privacy manifest inside it",
                "Update the SDK. Its own maker must ship the manifest, and adding it to yours does not help (ITMS-91061). "
                "Apple requires it for a new app, and for an update that adds the SDK.", sorted(hits["no-manifest"]))
    if no_origin:
        rep.notes.append("No SDK signature file was found for " + ", ".join(sorted(no_origin)) + ". Apple asks for one only when a listed SDK is added as "
                         "a ready-made binary (ITMS-91065). If you build it from source, nothing is missing.")

    # Privacy manifests, all of them, and the APIs each binary imports
    library, declared, borrowed = [], {}, set()
    validate = manifest_checker()
    for name in sorted(infos):
        if not (name.startswith(app) and name.endswith("/PrivacyInfo.xcprivacy")):
            continue
        try:
            data = plist(name)
        except Exception:  # as above, every failure means the file cannot be read
            hit("unreadable", short(name))
            continue
        found = []
        validate(data, short(name), found)
        if name == app + "PrivacyInfo.xcprivacy":
            for sev, ident, msg in found:
                rep.add(sev, ident, msg, "Correct this privacy manifest in the app target.")
        else:
            library += [msg for _, _, msg in found]
        home = owner(name)
        names = {a.get("NSPrivacyAccessedAPIType") for a in data.get("NSPrivacyAccessedAPITypes") or [] if isinstance(a, dict)}
        while home in static:  # its code is in the bundle that holds it
            home = owner(home[:-1])
            borrowed |= names
        declared.setdefault(home, set()).update(names)
    if "unreadable" in hits:
        rep.add("critical", "APPLE-MANIFEST-UNREADABLE", "A privacy manifest in the app cannot be read", "Rebuild it with plutil or update the SDK.", hits["unreadable"])
    if library:
        # Apple's own swift-crypto ships such a manifest, so this one finding alone is not read as a refusal.
        rep.add("medium", "APPLE-SDK-PRIVACY-MANIFEST-INVALID", "A library ships a privacy manifest that does not follow Apple's format",
                "Update the library. If Apple names it in an email after the upload, its maker has to correct it.", library)
    extension, framework = [], []
    for folder, exe in binaries.items():
        missing = reasons_missing(exe, declared.get(folder, set()))
        if not missing:
            continue
        if folder == app:
            if app + "PrivacyInfo.xcprivacy" in infos:
                rep.add("critical", "APPLE-REQUIRED-REASON-UNDECLARED", "The app binary uses a required reason API that no privacy manifest declares",
                        "Declare each category with its reason in PrivacyInfo.xcprivacy. Apple does not accept the upload without it (ITMS-91053).", missing)
            else:
                rep.add("critical", "APPLE-PRIVACY-MANIFEST-MISSING", "The app uses a required reason API and has no PrivacyInfo.xcprivacy at its top level",
                        "Add PrivacyInfo.xcprivacy to the app target and declare each category with its reason (ITMS-91053).", missing)
        else:
            line = f"{short(folder)} uses {', '.join(m[len('NSPrivacyAccessedAPICategory'):] for m in missing)}"
            (framework if folder.endswith(".framework/") else extension).append(line)
    if extension:
        rep.add("high", "APPLE-REQUIRED-REASON-UNDECLARED", "An app extension or watch app uses a required reason API its own privacy manifest does not declare",
                "Add PrivacyInfo.xcprivacy to that target too. Apple wants it in the bundle that holds the code.", extension)
    if framework:
        rep.add("medium", "APPLE-REQUIRED-REASON-UNDECLARED", "An embedded framework uses a required reason API its own privacy manifest does not declare",
                "Update the library. Apple wants the manifest inside the framework, and the one in your app does not cover it.", framework)
    if borrowed:
        rep.notes.append("A static library declares a required reason API in its own manifest. If Apple still names that API after the upload, declare it in the app's manifest too.")
    rep.notes.append("Required reason codes are not compared with Apple's list, and systemUptime, fileModificationDate and activeInputModes are not looked for.")
    rep.notes.append(f"Embedded frameworks. {sum(f.endswith('.framework/') for f in inside)}. An SDK built into the app binary cannot be seen here.")


def audit(path, today=None):
    rep = Report(path)
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            twice = len(names) - len(set(names))
            if twice:
                rep.unread.append(f"{twice} file name(s) that are in the archive twice, so the store may read the other copy")
            check_names(rep, zf)
            kinds = []
            if any(n.startswith("Payload/") for n in names):
                kinds.append(lambda: audit_ios(rep, zf))
            for mark, bundle in (("BundleConfig.pb", True), ("AndroidManifest.xml", False)):
                if mark in names:
                    kinds.append(lambda bundle=bundle: audit_android(rep, zf, today or datetime.date.today(), bundle))
            if not kinds:
                raise Unread("this is not an .ipa, .apk or .aab file")
            if len(kinds) > 1:
                rep.unread.append("which kind of app this is, because it holds the parts of more than one")
            for run in kinds:
                try:
                    run()
                except Unread as exc:
                    rep.unread.append(str(exc))
                except Exception as exc:
                    # A damaged file fails in many ways. Each one is reported as not read and never as a pass.
                    rep.unread.append(f"the rest of the file ({type(exc).__name__}. {exc})")
            check_sums(rep, zf)
    except Unread as exc:
        rep.unread.append(str(exc))
    except Exception as exc:
        rep.unread.append(f"the rest of the file ({type(exc).__name__}. {exc})")
    rep.findings.sort(key=lambda f: RANK[f["severity"]])
    return rep


def clean(text):
    """One printable line. A name inside the file is not ours, so no control character reaches the terminal."""
    text = str(text)
    return "".join(c if c.isprintable() else "?" for c in text[:4 * MAX_TEXT]) + ("..." if len(text) > 4 * MAX_TEXT else "")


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
    for u in rep.unread[:20]:
        print(f"Not read. {clean(u)}")
    if len(rep.unread) > 20:
        print(f"Not read. and {len(rep.unread) - 20} more")
    print("")
    print(f"Summary. critical={rep.count('critical')} high={rep.count('high')} medium={rep.count('medium')}")
    if rep.count("critical"):
        print("BLOCKED. Fix each critical line above, build again, and audit the new file.")
    elif rep.unread:
        print("NOT CHECKED. A part of this file could not be read, so this is not a pass.")
    else:
        more = " Read the high findings above before you upload." if rep.count("high") else ""
        print(f"CLEAR. No critical finding in the built file.{more} Run the guard on the source too.")


def main(argv):
    as_json = "--json" in argv
    paths = [a for a in argv if a != "--json"]
    if paths in (["-h"], ["--help"]):
        print(USAGE.strip())
        return 0
    unknown = [a for a in paths if a.startswith("-")]
    if unknown or not paths:
        print(f"artifact-audit. {'unknown option ' + clean(unknown[0]) if unknown else 'name an .ipa, .apk or .aab file'}.", file=sys.stderr)
        return 1
    limit = min(number(os.environ.get("APP_STORE_ARTIFACT_SECONDS")) or MAX_SECONDS, 86400)
    reps, clock = [], threading.Timer(limit, lambda: give_up(list(reps), paths, as_json, limit))
    clock.daemon = True
    clock.start()
    for p in paths:
        reps.append(audit(p))
    clock.cancel()
    return report(reps, as_json)


def give_up(done, paths, as_json, limit):
    """The time is up. Print what is known, name every file that was not read, and leave."""
    for p in paths[len(done):]:
        done.append(Report(p))
        done[-1].unread.append(f"the file, because the audit took longer than {limit} seconds. Set APP_STORE_ARTIFACT_SECONDS to allow more")
    code = report(done, as_json)
    sys.stdout.flush()
    os._exit(code)


def report(reps, as_json):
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
