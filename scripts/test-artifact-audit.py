#!/usr/bin/env python3
"""Tests for artifact-audit.py. Every app file is built here byte by byte, so no real app is needed."""

import contextlib
import datetime
import importlib.util
import io
import json
import os
import plistlib
import struct
import subprocess
import sys
import tempfile
import time
import warnings
import zipfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "artifact_audit", os.path.join(HERE, "artifact-audit.py")
)
AA = importlib.util.module_from_spec(spec)
spec.loader.exec_module(AA)

BEFORE, AFTER = datetime.date(2027, 1, 31), datetime.date(2027, 2, 1)
PERM = "android.permission."
LIB = "lib/arm64-v8a/liba.so"
IDS = {v: k for k, v in AA.ATTR_IDS.items()}
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{'' if ok else '  ' + str(detail)}")


# ----- builders -----
def manifest(target="36", app=None, perms=(), feats=(), comps=()):
    """A manifest as nested tuples of (element, attributes, children)."""
    kids = [("uses-sdk", {"targetSdkVersion": target} if target else {}, [])]
    kids += [("uses-permission", {"name": p}, []) for p in perms]
    kids += [("uses-feature", dict(f), []) for f in feats]
    return ("manifest", {}, kids + [("application", app or {}, list(comps))])


def axml(tree, utf8=False, hide_names=False):
    names = list(IDS)
    strings = ["" if hide_names else n for n in names] + [AA.AND]
    body = b""

    def idx(s):
        if s not in strings[len(names) :]:
            strings.append(s)
        return len(names) + strings[len(names) :].index(s)

    def emit(node):
        nonlocal body
        name, attrs, kids = node
        raw = b""
        for k, v in attrs.items():
            kind, val = (
                (0x12, -1 if v == "true" else 0)
                if v in ("true", "false")
                else (0x10, int(v))
                if v.isdigit()
                else ((0x01, int(v[1:], 16)) if v.startswith("@") else (0x03, idx(v)))
            )
            raw += struct.pack(
                "<iiiHBBi", len(names), names.index(k), -1, 8, 0, kind, val
            )
        ext = struct.pack("<iiHHHHHH", -1, idx(name), 20, 20, len(attrs), 0, 0, 0) + raw
        body += struct.pack("<HHIii", 0x0102, 16, 16 + len(ext), 1, -1) + ext
        for kid in kids:
            emit(kid)
        body += struct.pack("<HHIiiii", 0x0103, 16, 24, 1, -1, -1, idx(name))

    emit(tree)
    data, offs = b"", []
    for s in strings:
        offs.append(len(data))
        e = s.encode("utf-8" if utf8 else "utf-16-le")
        data += (
            bytes([len(s), len(e)]) + e + b"\0"
            if utf8
            else struct.pack("<H", len(s)) + e + b"\0\0"
        )
    data += b"\0" * (-len(data) % 4)
    start = 28 + 4 * len(offs)
    pool = struct.pack(
        "<HHIIIIII",
        1,
        28,
        start + len(data),
        len(offs),
        0,
        0x100 if utf8 else 0,
        start,
        0,
    )
    pool += struct.pack(f"<{len(offs)}I", *offs) + data
    ids = struct.pack("<HHI", 0x0180, 8, 8 + 4 * len(names)) + struct.pack(
        f"<{len(names)}I", *IDS.values()
    )
    return (
        struct.pack("<HHI", 3, 8, 8 + len(pool) + len(ids) + len(body))
        + pool
        + ids
        + body
    )


def varint(n):
    out = b""
    while n > 127:
        out, n = out + bytes([n & 127 | 128]), n >> 7
    return out + bytes([n])


def field(num, val):
    if isinstance(val, int):
        return varint(num << 3) + varint(val)
    val = val.encode() if isinstance(val, str) else val
    return varint(num << 3 | 2) + varint(len(val)) + val


def proto(node):
    name, attrs, kids = node
    el = field(3, name)
    for k, v in attrs.items():
        el += field(4, field(1, AA.AND) + field(2, k) + field(3, v) + field(5, IDS[k]))
    return field(1, el + b"".join(field(5, proto(k)) for k in kids))


def elf(align=0x4000, relro=None, bits=2, loads=((0, 0x8000),)):
    """Loaded segments as (start, size), by default one of 0x8000 bytes, and a RELRO part as (start, size)."""
    heads = [(1, *part, align) for part in loads] + ([(0x6474E552, *relro, 1)] if relro else [])
    out = (
        b"\x7fELF"
        + bytes([bits, 1, 1])
        + b"\0" * 9
        + struct.pack(
            "<HHIQQQIHHHHHH", 3, 183, 1, 0, 64, 0, 0, 64, 56, len(heads), 0, 0, 0
        )
    )
    return out + b"".join(
        struct.pack("<IIQQQQQQ", k, 6, 0, v, v, m, m, a) for k, v, m, a in heads
    )


def pack(path, parts, align=None):
    """A ZIP. A part given as (bytes, True) is stored, and align pads its data to that boundary."""
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in parts.items():
            data, stored = data if isinstance(data, tuple) else (data, False)
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
            if stored and align:
                at = zf.fp.tell() + 30 + len(name.encode())
                pad = -(at + 4) % align
                info.extra = struct.pack("<HH", 0xD935, pad) + b"\0" * pad
            zf.writestr(info, data)


def sign_v2(path, ident=0x7109871A):
    """Puts an APK signing block with one scheme in front of the central directory, as apksigner does."""
    with zipfile.ZipFile(path) as zf:
        start = zf.start_dir
    with open(path, "rb") as fh:
        data = fh.read()
    pair = struct.pack("<QI", 8, ident) + b"CERT"
    size = struct.pack("<Q", len(pair) + 24)
    data = data[:start] + size + pair + size + b"APK Sig Block 42" + data[start:]
    end = data.rindex(b"PK" + bytes([5, 6])) + 16
    with open(path, "wb") as fh:
        fh.write(data[:end] + struct.pack("<I", start + len(pair) + 32) + data[end + 4:])


def signature(owner):
    """The first bytes of a real PKCS #7 signature, and the name of the certificate."""
    return b"0" + bytes.fromhex("82010006092a864886f70d010702") + owner


CERT = {"META-INF/CERT.SF": b"x", "META-INF/CERT.RSA": signature(b"CN=Example Upload Key")}


def apk(
    tmp, tree=None, libs=None, cert=CERT, align=0x4000, today=BEFORE, raw=None, **more
):
    path = os.path.join(tmp, "a.apk")
    parts = {"AndroidManifest.xml": raw or axml(tree or manifest())}
    parts.update(libs or {})
    parts.update(cert)
    parts.update(more.get("extra", {}))
    pack(path, parts, align)
    if cert and more.get("v2", 0x7109871A):
        sign_v2(path, more.get("v2", 0x7109871A))
    return AA.audit(path, today)


def write_sample(path, app):
    """A small signed APK with these attributes on its application, for the guard's own tests."""
    pack(path, {"AndroidManifest.xml": axml(manifest(app=app)), **CERT})
    sign_v2(path)


def aab(tmp, tree=None, libs=None, config=b"", cert=CERT, today=BEFORE):
    path = os.path.join(tmp, "a.aab")
    parts = {
        "BundleConfig.pb": config,
        "base/manifest/AndroidManifest.xml": proto(tree or manifest()),
    }
    parts.update(libs or {})
    parts.update(cert)
    pack(path, parts)
    return AA.audit(path, today)


def macho(cpu=0x0100000C, platform=2, names=(), signed=True, ents=None, code=0xFADE0C02, more=0, kind=2, binds=None):
    """`code` is the type of the code directory, and `more` adds entries in front of the entitlements.
    `binds` is ("new" or "old", the bytes of the loader's import names)."""
    table = b"\0" + b"".join(n + b"\0" for n in (b"_start", *names))
    xml = plistlib.dumps(ents or {})
    sig = (
        struct.pack(">III", 0xFADE0CC0, 36 + 8 * more + len(xml), 2 + more)
        + struct.pack(">II", 0, 28 + 8 * more) * (1 + more)
        + struct.pack(">II", 5, 36 + 8 * more)
        + struct.pack(">II", code, 8)
        + struct.pack(">II", 0xFADE7171, 8 + len(xml))
        + xml
    )
    loads, plain = b"", len(table)
    if binds:
        new = binds[0] == "new"
        text = struct.pack("<7I", 0, 0, 0, 28, 1, 1, 0) + binds[1] if new else binds[1]
        at = 32 + 48 + (16 if signed else 0) + (16 if new else 48) + plain
        loads = struct.pack("<4I", 0x80000034, 16, at, len(text)) if new else struct.pack("<12I", 0x80000022, 48, 0, 0, at, len(text), *[0] * 6)
        table += text
    size = 24 + 24 + (16 if signed else 0) + len(loads)
    end = 32 + size
    cmds = struct.pack("<IIIIII", 2, 24, 0, 0, end, plain) + struct.pack(
        "<IIIIII", 0x32, 24, platform, 0, 0, 0
    )
    if signed:
        cmds += struct.pack("<IIII", 0x1D, 16, end + len(table), len(sig))
    return (
        struct.pack("<IIIIIIII", 0xFEEDFACF, cpu, 0, kind, (3 if signed else 2) + bool(loads), size, 0, 0)
        + cmds
        + loads
        + table
        + (sig if signed else b"")
    )


def fat(*slices):
    at, head, body = (
        8 + 20 * len(slices),
        struct.pack(">II", 0xCAFEBABE, len(slices)),
        b"",
    )
    for s in slices:
        head += struct.pack(
            ">IIIII", struct.unpack_from("<I", s, 4)[0], 0, at + len(body), len(s), 0
        )
        body += s
    return head + body


INFO = {
    "CFBundleExecutable": "App",
    "DTSDKName": "iphoneos26.1",
    "DTPlatformName": "iphoneos",
    "MinimumOSVersion": "15.0",
    "ITSAppUsesNonExemptEncryption": False,
}
GOOD_PRIVACY = {
    "NSPrivacyTracking": False,
    "NSPrivacyAccessedAPITypes": [
        {
            "NSPrivacyAccessedAPIType": "NSPrivacyAccessedAPICategoryUserDefaults",
            "NSPrivacyAccessedAPITypeReasons": ["CA92.1"],
        }
    ],
}
DEFAULTS = b"_OBJC_CLASS_$_NSUserDefaults"


def framework(name, privacy=True, exe=None, signed=True, at="Frameworks/"):
    base = f"{at}{name}.framework/"
    out = {
        base + "Info.plist": plistlib.dumps({"CFBundleExecutable": name}),
        base + name: exe or macho(),
    }
    if signed:
        out[base + "_CodeSignature/CodeResources"] = b"x"
    if privacy:
        out[base + "PrivacyInfo.xcprivacy"] = plistlib.dumps(
            {"NSPrivacyTracking": False}
        )
    return out


def ipa(
    tmp,
    info=None,
    exe=None,
    parts=None,
    privacy=GOOD_PRIVACY,
    profile=None,
    outside=None,
):
    path = os.path.join(tmp, "a.ipa")
    app = {
        "Info.plist": plistlib.dumps(
            dict(INFO, **(info or {})), fmt=plistlib.FMT_BINARY
        ),
        "App": exe or macho(names=[DEFAULTS]),
    }
    if privacy is not None:
        app["PrivacyInfo.xcprivacy"] = plistlib.dumps(privacy)
    if profile is not None:
        app["embedded.mobileprovision"] = (
            b"\x30\x82junk" + plistlib.dumps(profile) + b"\x00\xffmore"
        )
    app.update(parts or {})
    full = {"Payload/App.app/" + k: v for k, v in app.items()}
    full.update(outside or {})
    pack(path, full)
    return AA.audit(path)


def found(rep):
    return {f["id"]: f["severity"] for f in rep.findings}


def expect(name, rep, want, unread=False):
    got = found(rep)
    check(name, got == want and bool(rep.unread) == unread, (got, rep.unread))


# ----- Android -----
def android(tmp):
    expect("apk-1 a clean APK has no finding", apk(tmp), {})
    expect(
        "apk-2 a UTF-8 string pool reads the same",
        apk(tmp, raw=axml(manifest("30"), utf8=True)),
        {"GOOGLE-TARGET-API": "critical"},
    )
    expect(
        "apk-3 attribute names removed by a shrinker still count",
        apk(tmp, raw=axml(manifest("36", {"debuggable": "true"}), hide_names=True)),
        {"ANDROID-DEBUGGABLE-RELEASE": "critical"},
    )
    expect("aab-1 a clean bundle has no finding", aab(tmp), {})
    for make, kind in ((apk, "apk"), (aab, "aab")):
        expect(
            f"{kind}-4 target 35 blocks",
            make(tmp, manifest("35")),
            {"GOOGLE-TARGET-API": "critical"},
        )
        expect(
            f"{kind}-5 debuggable blocks",
            make(tmp, manifest(app={"debuggable": "true"})),
            {"ANDROID-DEBUGGABLE-RELEASE": "critical"},
        )
        expect(
            f"{kind}-6 debuggable false does not",
            make(tmp, manifest(app={"debuggable": "false", "testOnly": "false"})),
            {},
        )
        expect(
            f"{kind}-7 testOnly blocks",
            make(tmp, manifest(app={"testOnly": "true"})),
            {"ANDROID-TEST-ONLY-BUILD": "critical"},
        )
        expect(
            f"{kind}-8 a missing target is not a pass",
            make(tmp, manifest(None)),
            {},
            unread=True,
        )
        expect(
            f"{kind}-9 a library permission is named",
            make(tmp, manifest(perms=[PERM + "READ_SMS", PERM + "INTERNET"])),
            {"GOOGLE-PERM-SMS-CALLLOG": "high"},
        )
        expect(
            f"{kind}-10 the debug certificate blocks",
            make(tmp, cert={"META-INF/A.SF": b"x", "META-INF/A.RSA": signature(b"CN=Android Debug")}),
            {"ANDROID-DEBUG-CERTIFICATE": "critical"},
        )
        expect(
            f"{kind}-11 an unsigned file is reported",
            make(tmp, cert={}),
            {"ANDROID-ARTIFACT-UNSIGNED": "high"},
        )
    watch = [{"name": "android.hardware.type.watch"}]
    expect(
        "apk-12 a watch app may target 35", apk(tmp, manifest("35", feats=watch)), {}
    )
    expect(
        "apk-13 a watch app at 34 blocks",
        apk(tmp, manifest("34", feats=watch)),
        {"GOOGLE-TARGET-API": "critical"},
    )
    tv = {"name": "android.software.leanback"}
    expect("apk-14 a TV app may target 34", apk(tmp, manifest("34", feats=[tv])), {})
    expect(
        "apk-15 a phone app with optional TV support may not",
        apk(tmp, manifest("34", feats=[dict(tv, required="false")])),
        {"GOOGLE-TARGET-API": "critical"},
    )
    rep = apk(tmp, manifest(app={"debuggable": "@7f050001"}))
    check(
        "apk-16 a debuggable value behind a resource is named",
        found(rep) == {} and any("android:debuggable" in n for n in rep.unread),
        rep.unread,
    )
    flt = ("intent-filter", {}, [])
    act = ("activity", {"name": ".Main"}, [flt])
    expect(
        "apk-17 an intent filter with no exported value blocks",
        apk(tmp, manifest(comps=[act])),
        {"ANDROID-EXPORTED-MISSING": "critical"},
    )
    expect(
        "apk-18 one that sets it does not",
        apk(
            tmp,
            manifest(
                comps=[
                    ("activity", {"name": ".Main", "exported": "false"}, [flt]),
                    ("activity", {"name": ".B"}, []),
                ]
            ),
        ),
        {},
    )
    fgs = [("service", {"name": ".S", "foregroundServiceType": "1"}, [])]
    expect(
        "apk-19 a foreground service needs its permission",
        apk(tmp, manifest(comps=fgs)),
        {"ANDROID-FGS-PERMISSION-MISSING": "high"},
    )
    expect(
        "apk-20 and is quiet with it",
        apk(tmp, manifest(comps=fgs, perms=[PERM + "FOREGROUND_SERVICE", PERM + "FOREGROUND_SERVICE_DATA_SYNC"])),
        {},
    )


def sixteen_kb(tmp):
    small, good = {LIB: (elf(0x1000), True)}, {LIB: (elf(), True)}
    expect(
        "kb-1 a 4 KB library is high before the date",
        apk(tmp, libs=small),
        {"ANDROID-16KB-PAGE-SIZE": "high"},
    )
    expect(
        "kb-2 and critical from 1 February 2027",
        apk(tmp, libs=small, today=AFTER),
        {"ANDROID-16KB-PAGE-SIZE": "critical"},
    )
    expect("kb-3 a 16 KB library passes", apk(tmp, libs=good, today=AFTER), {})
    expect(
        "kb-4 a 64 KB library passes",
        apk(tmp, libs={LIB: (elf(0x10000), True)}, today=AFTER),
        {},
    )
    expect(
        "kb-5 the rule starts at target 35",
        apk(
            tmp,
            manifest("34", feats=[{"name": "android.software.leanback"}]),
            libs=small,
            today=AFTER,
        ),
        {},
    )
    expect(
        "kb-6 a 32-bit library beside its 64-bit pair is fine",
        apk(
            tmp,
            libs=dict(good, **{"lib/armeabi-v7a/liba.so": (elf(0x1000, bits=1), True)}),
        ),
        {},
    )
    rep = apk(tmp, libs=dict(good, **{"lib/arm64-v8a/libloader.so": (elf(0x1000, bits=1), True)}))
    expect("kb-6 a 32-bit helper in a 64-bit folder is no gap", rep, {})
    lonely = {n: (elf(0x1000, bits=1), True) for n in ("lib/arm64-v8a/liba.so", "lib/armeabi-v7a/liba.so")}
    expect("kb-6 a 64-bit folder with only 32-bit files does not count", apk(tmp, libs=lonely), {"ANDROID-64BIT-ABI-MISSING": "high"})
    check("kb-6 and a note names it", any("libloader.so" in n for n in rep.notes), rep.notes)
    expect(
        "kb-7 a 32-bit library alone is not",
        apk(tmp, libs={"lib/armeabi-v7a/liba.so": b"x"}),
        {"ANDROID-64BIT-ABI-MISSING": "high"},
    )
    expect(
        "kb-8 a stored library off the 16 KB line",
        apk(tmp, libs=good, align=0x1000, extra={}),
        {}
        if zip_offset(tmp) % AA.PAGE == 0
        else {"ANDROID-16KB-ZIP-ALIGNMENT": "high"},
    )
    expect(
        "kb-9 a stored library with no alignment",
        apk(tmp, libs=good, align=None),
        {"ANDROID-16KB-ZIP-ALIGNMENT": "high"},
    )
    expect(
        "kb-10 a compressed library needs none",
        apk(tmp, libs={LIB: elf()}, align=None),
        {},
    )
    expect(
        "kb-11 RELRO that shares its last page",
        apk(tmp, libs={LIB: (elf(relro=(0, 0x5000)), True)}),
        {"ANDROID-16KB-RELRO": "medium"},
    )
    expect(
        "kb-12 RELRO that ends on a page",
        apk(tmp, libs={LIB: (elf(relro=(0, 0x4000)), True)}),
        {},
    )
    expect(
        "kb-13 RELRO that fills its segment",
        apk(tmp, libs={LIB: (elf(relro=(0x100, 0x7F00)), True)}),
        {},
    )
    rounded, shared = ((0x5C40, 0x390), (0x9FD0, 0x100)), ((0x5C40, 0x390), (0x6000, 0x100))
    for name, loads, want in (("alone on its page", rounded, {}), ("beside writable data", shared, {"ANDROID-16KB-RELRO": "medium"})):
        lib = elf(relro=(0x5C40, 0x3C0), loads=loads)
        expect(f"kb-13 RELRO rounded past its segment, {name}", apk(tmp, libs={LIB: (lib, True)}), want)
    expect(
        "kb-14 a library that is no library is not a pass",
        apk(tmp, libs={LIB: b"hello" * 99}),
        {},
        unread=True,
    )
    expect(
        "kb-15 a bundle is read the same way",
        aab(tmp, libs={"base/" + LIB: elf(0x1000)}),
        {"ANDROID-16KB-PAGE-SIZE": "high"},
    )
    ask = field(2, field(2, field(1, 1) + field(2, 2)))
    narrow = {
        "off": field(2, field(2, field(2, 1))),
        "4 KB": field(2, field(2, field(1, 1) + field(2, 1))),
        "no value": field(2, field(2, field(1, 1))),
    }
    libs, old = {"base/" + LIB: elf()}, {"base/lib/armeabi-v7a/liba.so": elf(bits=1)}
    expect("kb-16 a bundle that asks for 16 KB passes", aab(tmp, libs=libs, config=ask), {})
    expect("kb-16 so does one that compresses its libraries", aab(tmp, libs=libs, config=narrow["off"]), {})
    for name in ("4 KB", "no value"):
        zipped = {"ANDROID-16KB-ZIP-ALIGNMENT": "high"}
        expect(f"kb-16 a bundle set to {name} does not", aab(tmp, libs=libs, config=narrow[name]), zipped)
    expect("kb-16 below target 35 it does", aab(tmp, manifest("34", feats=[{"name": "android.software.leanback"}]), libs, narrow["4 KB"]), {})
    expect("kb-17 a bundle with no 64-bit library blocks", aab(tmp, libs=old, config=narrow["4 KB"]), {"ANDROID-64BIT-ABI-MISSING": "critical"})
    expect("kb-17 the oldest ARM folder counts too", apk(tmp, libs={"lib/armeabi/liba.so": b"x"}), {"ANDROID-64BIT-ABI-MISSING": "high"})
    kept = manifest()
    kept[2][0][1]["maxSdkVersion"] = "27"
    expect("kb-17 an app for Android 8.1 and older needs none", aab(tmp, kept, old), {})
    v1 = {"ANDROID-SIGNATURE-V1-ONLY": "critical"}
    expect("sig-1 an APK with only a v1 signature blocks", apk(tmp, v2=0), v1)
    expect("sig-2 an unknown block is no v2 signature", apk(tmp, v2=0x42726577), v1)
    expect("sig-3 a v3 signature is enough", apk(tmp, v2=0xF05368C0), {})
    expect("sig-4 a bundle needs only v1", aab(tmp), {})
    hold = PERM + "FOREGROUND_SERVICE"
    for n, (kind, perms, want) in enumerate((
        ("dataSync", [hold], True), ("1", [hold], True), ("0x8", [hold], True), ("dataSync|location", [hold, hold + "_DATA_SYNC"], True),
        ("1", [hold, hold + "_DATA_SYNC"], False), ("2048", [hold], False), ("shortService", [hold], False),
        ("1073741825", [hold, hold + "_DATA_SYNC", hold + "_SPECIAL_USE"], False), ("@7f010001", [hold], False),
    )):
        tree = manifest(perms=perms, comps=[("service", {"name": ".S", "foregroundServiceType": kind}, [])])
        got = [f["id"] for f in apk(tmp, tree).findings if f["id"] == "ANDROID-FGS-PERMISSION-MISSING"]
        check(f"fgs-{n} type {kind} with {len(perms)} permission(s)", bool(got) == want, got)
    expect(
        "arsc-1 a compressed resource table blocks",
        apk(tmp, extra={"resources.arsc": b"x" * 64}),
        {"ANDROID-RESOURCES-ARSC-ALIGNMENT": "critical"},
    )
    expect(
        "arsc-2 a stored and aligned one passes",
        apk(tmp, extra={"resources.arsc": (b"x" * 64, True)}),
        {},
    )


def zip_offset(tmp):
    path = os.path.join(tmp, "probe.apk")
    pack(path, {"AndroidManifest.xml": axml(manifest()), LIB: (elf(), True)}, 0x1000)
    with zipfile.ZipFile(path) as zf, open(path, "rb") as fh:
        return AA.data_offset(fh, zf.getinfo(LIB))


# ----- iOS -----
def ios(tmp):
    expect("ipa-1 a clean app has no finding", ipa(tmp), {})
    expect(
        "ipa-2 an iOS 18 SDK blocks",
        ipa(tmp, {"DTSDKName": "iphoneos18.5"}),
        {"APPLE-SDK-TOO-OLD": "critical"},
    )
    expect(
        "ipa-3 no SDK name is not a pass", ipa(tmp, {"DTSDKName": ""}), {}, unread=True
    )
    expect(
        "ipa-4 a simulator build blocks",
        ipa(
            tmp,
            {"DTPlatformName": "iphonesimulator", "DTSDKName": "iphonesimulator26.1"},
            exe=macho(platform=7, names=[DEFAULTS]),
        ),
        {"APPLE-SIMULATOR-BUILD": "critical", "APPLE-SIMULATOR-SLICE": "critical"},
    )
    expect(
        "ipa-5 iOS 12 support is reported",
        ipa(tmp, {"MinimumOSVersion": "12.4"}),
        {"APPLE-MIN-DEPLOYMENT-TARGET-IOS13": "critical"},
    )
    expect(
        "ipa-6 a purpose string with a build variable blocks",
        ipa(tmp, {"NSCameraUsageDescription": "$(CAMERA)"}),
        {"APPLE-5.1.1-MISSING-USAGE-DESCRIPTION": "critical"},
    )
    expect(
        "ipa-7 a written one does not",
        ipa(tmp, {"NSCameraUsageDescription": "Scan a receipt"}),
        {},
    )
    expect(
        "ipa-8 get-task-allow blocks",
        ipa(tmp, exe=macho(names=[DEFAULTS], ents={"get-task-allow": True})),
        {"APPLE-NOT-APP-STORE-SIGNED": "critical"},
    )
    expect(
        "ipa-9 a profile with devices blocks",
        ipa(tmp, profile={"ProvisionedDevices": ["x"]}),
        {"APPLE-NOT-APP-STORE-SIGNED": "critical"},
    )
    expect(
        "ipa-10 a store profile does not",
        ipa(tmp, profile={"Entitlements": {"get-task-allow": False}}),
        {},
    )
    expect(
        "ipa-11 a listed SDK with its manifest passes",
        ipa(tmp, parts=framework("Alamofire")),
        {},
    )
    rep = ipa(tmp, parts=framework("alamofire", privacy=False))
    expect(
        "ipa-12 one without it is reported",
        rep,
        {"APPLE-SDK-PRIVACY-MANIFEST-MISSING": "high"},
    )
    check(
        "ipa-13 its missing signature file is a note",
        any("ITMS-91065" in n for n in rep.notes),
        rep.notes,
    )
    rep = ipa(
        tmp,
        parts=framework("Alamofire"),
        outside={"Signatures/Alamofire.xcframework-ios.signature": b"x"},
    )
    check(
        "ipa-14 a signature file ends that note",
        not any("ITMS-91065" in n for n in rep.notes),
        rep.notes,
    )
    expect(
        "ipa-15 an SDK that is not on the list is quiet",
        ipa(tmp, parts=framework("MyKit", privacy=False)),
        {},
    )
    expect(
        "ipa-16 an unsigned framework blocks",
        ipa(tmp, parts=framework("MyKit", signed=False)),
        {"APPLE-FRAMEWORK-UNSIGNED": "critical"},
    )
    expect(
        "ipa-17 a framework binary without a signature blocks",
        ipa(tmp, parts=framework("MyKit", exe=macho(signed=False))),
        {"APPLE-FRAMEWORK-UNSIGNED": "critical"},
    )
    expect(
        "ipa-18 a simulator slice blocks",
        ipa(tmp, parts=framework("MyKit", exe=fat(macho(), macho(0x01000007, 7)))),
        {"APPLE-SIMULATOR-SLICE": "critical"},
    )
    expect(
        "ipa-19 two device slices do not",
        ipa(tmp, parts=framework("MyKit", exe=fat(macho(), macho(12)))),
        {},
    )
    inner = framework("In", at="Frameworks/Out.framework/Frameworks/")
    expect(
        "ipa-20 a framework inside a framework blocks",
        ipa(tmp, parts=dict(framework("Out"), **inner)),
        {"APPLE-NESTED-FRAMEWORK": "critical"},
    )
    expect(
        "ipa-21 UIWebView in a framework blocks",
        ipa(
            tmp, parts=framework("MyKit", exe=macho(names=[b"_OBJC_CLASS_$_UIWebView"]))
        ),
        {"IONIC-UIWEBVIEW-DEPRECATED": "critical"},
    )
    expect(
        "ipa-22 a longer name does not",
        ipa(
            tmp,
            parts=framework(
                "MyKit", exe=macho(names=[b"_OBJC_CLASS_$_UIWebViewHelper"])
            ),
        ),
        {},
    )
    expect(
        "ipa-23 UserDefaults with no manifest blocks",
        ipa(tmp, privacy=None),
        {"APPLE-PRIVACY-MANIFEST-MISSING": "critical"},
    )
    expect(
        "ipa-24 an app that uses no such API needs none",
        ipa(tmp, privacy=None, exe=macho()),
        {},
    )
    expect(
        "ipa-25 a category the manifest leaves out is reported",
        ipa(tmp, exe=macho(names=[DEFAULTS, b"_statfs"])),
        {"APPLE-REQUIRED-REASON-UNDECLARED": "critical"},
    )
    both = {
        "Kit_Kit.bundle/PrivacyInfo.xcprivacy": plistlib.dumps(
            {
                "NSPrivacyAccessedAPITypes": [
                    {
                        "NSPrivacyAccessedAPIType": "NSPrivacyAccessedAPICategoryDiskSpace",
                        "NSPrivacyAccessedAPITypeReasons": ["E174.1"],
                    }
                ]
            }
        )
    }
    expect(
        "ipa-26 a static library may declare it",
        ipa(tmp, exe=macho(names=[DEFAULTS, b"_statfs"]), parts=both),
        {},
    )
    bad = {
        "NSPrivacyTracking": True,
        "NSPrivacyAccessedAPITypes": GOOD_PRIVACY["NSPrivacyAccessedAPITypes"],
    }
    expect(
        "ipa-27 a wrong app manifest blocks",
        ipa(tmp, privacy=bad),
        {"APPLE-ITMS-91064-TRACKING-NO-DOMAINS": "critical"},
    )
    lib = {
        "Kit_Kit.bundle/PrivacyInfo.xcprivacy": plistlib.dumps(
            {"NSPrivacyAccessedAPITypes": []}
        )
    }
    expect(
        "ipa-28 a library manifest with an empty list does not",
        ipa(tmp, parts=lib),
        {"APPLE-SDK-PRIVACY-MANIFEST-INVALID": "medium"},
    )
    expect(
        "ipa-29 a manifest that cannot be read blocks",
        ipa(tmp, parts={"X.bundle/PrivacyInfo.xcprivacy": b"<plist"}),
        {"APPLE-MANIFEST-UNREADABLE": "critical"},
    )
    expect(
        "ipa-30 an app binary that is none is not a pass",
        ipa(tmp, exe=b"#!/bin/sh\n"),
        {},
        unread=True,
    )
    expect(
        "ipa-31 no export compliance key is reported",
        AA.audit(no_compliance(tmp)),
        {"APPLE-EXPORT-COMPLIANCE-MISSING": "high"},
    )


def declares(category):
    kind = {"NSPrivacyAccessedAPIType": "NSPrivacyAccessedAPICategory" + category, "NSPrivacyAccessedAPITypeReasons": ["C617.1"]}
    return plistlib.dumps({"NSPrivacyAccessedAPITypes": [kind]})


def extension(at="PlugIns/W.appex/", exe=None, info=None, privacy=None):
    out = {at + "Info.plist": plistlib.dumps({"CFBundleExecutable": "W", "DTSDKName": "iphoneos26.1", "DTPlatformName": "iphoneos", **(info or {})})}
    out[at + "W"] = exe or macho()
    if privacy:
        out[at + "PrivacyInfo.xcprivacy"] = privacy
    return out


def ios_bundles(tmp):
    """Every bundle inside the app is read, and each one answers for its own code."""
    undeclared, missing = "APPLE-REQUIRED-REASON-UNDECLARED", {"APPLE-PRIVACY-MANIFEST-MISSING": "critical"}
    signed, unsigned = [DEFAULTS], macho(names=[DEFAULTS], signed=False)
    expect("app-1 an unsigned app is no clean pass", ipa(tmp, exe=unsigned), {"APPLE-APP-UNSIGNED": "high"})
    loose = framework("MyKit", signed=False)
    expect("app-1 its frameworks are then not blamed", ipa(tmp, exe=unsigned, parts=loose), {"APPLE-APP-UNSIGNED": "high"})
    for at in ("PlugIns/W.appex/", "Extensions/W.appex/", "AppClips/W.app/", "Watch/W.app/", "Watch/W.app/PlugIns/X.appex/"):
        host = extension("Watch/W.app/") if at.startswith("Watch/W.app/P") else {}
        expect(f"app-2 a clean bundle in {at} is quiet", ipa(tmp, parts={**host, **extension(at)}), {})
        bad = extension(at, macho(0x01000007, 7, [b"_OBJC_CLASS_$_UIWebView", DEFAULTS], ents={"get-task-allow": True}),
                        {"DTSDKName": "iphoneos17.0", "NSCameraUsageDescription": ""})
        want = {"APPLE-SDK-TOO-OLD": "critical", "APPLE-SIMULATOR-SLICE": "critical", "IONIC-UIWEBVIEW-DEPRECATED": "critical",
                "APPLE-NOT-APP-STORE-SIGNED": "critical", "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION": "critical", undeclared: "high"}
        expect(f"app-2 every fault in {at} is found", ipa(tmp, parts={**host, **bad}), want)
        own = extension(at, privacy=declares("UserDefaults"))
        expect(f"app-3 a manifest in {at} does not cover the app", ipa(tmp, privacy=None, parts={**host, **own}), missing)
    uses = extension(exe=macho(names=signed), privacy=declares("UserDefaults"))
    expect("app-4 an extension with its own manifest passes", ipa(tmp, parts=uses), {})
    expect("app-4 the app's manifest does not cover it", ipa(tmp, parts=extension(exe=macho(names=signed))), {undeclared: "high"})
    expect("app-5 nor does it cover a framework", ipa(tmp, parts=framework("MyKit", exe=macho(names=signed))), {undeclared: "medium"})
    for n, (names, category) in enumerate((
        ([b"_NSURLVolumeAvailableCapacityKey"], "DiskSpace"), ([b"_NSFileSystemFreeSize"], "DiskSpace"), ([b"_NSFileModificationDate"], "FileTimestamp"),
        ([b"_NSURLCreationDateKey"], "FileTimestamp"), ([b"_getattrlist"], "DiskSpace"), ([b"_getattrlistat"], "FileTimestamp"), ([b"_getattrlistbulk"], "FileTimestamp"),
    )):
        expect(f"api-{n} {names[0].decode()} needs a reason", ipa(tmp, exe=macho(names=names)), {undeclared: "critical"})
        given = {"Kit.bundle/PrivacyInfo.xcprivacy": declares(category)}
        expect(f"api-{n} and {category} declares it", ipa(tmp, exe=macho(names=names), parts=given), {})
    still = {k: v for k, v in framework("Still").items() if k != "Frameworks/Still.framework/Still"}
    expect("lib-1 a static framework without a binary passes", ipa(tmp, parts=still), {})
    still["Frameworks/Still.framework/PrivacyInfo.xcprivacy"] = declares("DiskSpace")
    rep = ipa(tmp, exe=macho(names=[DEFAULTS, b"_statfs"]), parts=still)
    expect("lib-2 its manifest counts for the app that holds its code", rep, {})
    check("lib-2 and a note says so", any("static library" in n for n in rep.notes), rep.notes)
    for platform in (7, 8, 9, 12):
        kit = framework("MyKit", exe=macho(platform=platform))
        expect(f"sim-{platform} simulator code of this platform blocks", ipa(tmp, parts=kit), {"APPLE-SIMULATOR-SLICE": "critical"})
    inner = framework("MyKit", at="PlugIns/W.appex/Frameworks/")
    expect("place-1 a framework in an extension blocks", ipa(tmp, parts={**extension(), **inner}), {"APPLE-NESTED-FRAMEWORK": "critical"})
    watch = {**extension("Watch/W.app/"), **extension("Watch/W.app/PlugIns/X.appex/", info={"DTPlatformName": "watchos", "DTSDKName": "watchos26.1"}),
             **framework("MyKit", at="Watch/W.app/PlugIns/X.appex/Frameworks/")}
    expect("place-2 a watch extension may hold one", ipa(tmp, parts=watch), {})
    expect("place-3 a loose library is reported", ipa(tmp, parts={"Frameworks/libx.dylib": macho()}), {"APPLE-NESTED-FRAMEWORK": "high"})
    expect("place-4 Apple's Swift library is not", ipa(tmp, parts={"Frameworks/libswiftCore.dylib": macho()}), {})
    for symbol, key in (("AVCaptureDevice", "NSCameraUsageDescription"), ("AVCaptureDevice", "NSMicrophoneUsageDescription"),
                        ("CLLocationManager", "NSLocationWhenInUseUsageDescription"), ("PHPhotoLibrary", "NSPhotoLibraryAddUsageDescription"),
                        ("CNContactStore", "NSContactsUsageDescription")):
        kit = framework("MyKit", exe=macho(names=[b"_OBJC_CLASS_$_" + symbol.encode()]))
        expect(f"ask-1 {symbol} in a library needs {key}", ipa(tmp, parts=kit), {"APPLE-5.1.1-MISSING-USAGE-DESCRIPTION": "high"})
        expect(f"ask-2 and {key} is enough", ipa(tmp, {key: "Scan a receipt"}, parts=kit), {})
    for name in ("hermesvm", "absl", "DGCharts"):
        kit = framework(name, privacy=False)
        expect(f"sdk-1 {name} is a listed SDK under a newer name", ipa(tmp, parts=kit), {"APPLE-SDK-PRIVACY-MANIFEST-MISSING": "high"})


def edges(tmp):
    """Each limit from both sides, and each name a list holds."""
    def one(name, rep, ident, sev):
        check(name, found(rep).get(ident) == sev, (found(rep), rep.unread))

    for sdk, want in (("iphoneos25.4", {"APPLE-SDK-TOO-OLD": "critical"}), ("iphoneos26.0", {})):
        expect(f"edge-1 {sdk}", ipa(tmp, {"DTSDKName": sdk}), want)
    for feat, low in (("android.hardware.type.automotive", 35), ("android.software.leanback", 34), ("android.software.xr.api.spatial", 34)):
        for api, want in ((low, {}), (low - 1, {"GOOGLE-TARGET-API": "critical"})):
            expect(f"edge-2 {feat} at {api}", apk(tmp, manifest(str(api), feats=[{"name": feat}])), want)
    for perm, ident, sev in (
        ("ACCESS_BACKGROUND_LOCATION", "GOOGLE-PERM-BACKGROUND-LOCATION", "high"), ("MANAGE_EXTERNAL_STORAGE", "GOOGLE-PERM-ALL-FILES", "high"),
        ("QUERY_ALL_PACKAGES", "ANDROID-QUERY-ALL-PACKAGES", "high"), ("READ_CALL_LOG", "GOOGLE-PERM-SMS-CALLLOG", "high"),
        ("RECEIVE_MMS", "GOOGLE-PERM-SMS-CALLLOG", "high"), ("READ_MEDIA_IMAGES", "GOOGLE-PHOTO-VIDEO-PERMISSIONS-DECLARATION", "high"),
        ("READ_MEDIA_VIDEO", "GOOGLE-PHOTO-VIDEO-PERMISSIONS-DECLARATION", "high"),
    ):
        expect(f"edge-3 {perm}", apk(tmp, manifest(perms=[PERM + perm])), {ident: sev})
    expect("edge-3 the advertising ID", apk(tmp, manifest(perms=["com.google.android.gms.permission.AD_ID"])), {"ANDROID-ADVERTISING-ID": "medium"})
    tree = manifest()
    tree[2].append(("uses-permission-sdk-23", {"name": PERM + "READ_SMS"}, []))
    expect("edge-3 a permission for API 23 and later counts", apk(tmp, tree), {"GOOGLE-PERM-SMS-CALLLOG": "high"})
    flt, hold, tv = ("intent-filter", {}, []), PERM + "FOREGROUND_SERVICE", [{"name": "android.software.leanback"}]
    for kind in ("activity-alias", "service", "receiver"):
        expect(f"edge-4 {kind} with no exported value", apk(tmp, manifest(comps=[(kind, {"name": ".C"}, [flt])])), {"ANDROID-EXPORTED-MISSING": "critical"})
    for api, sev in (("31", "critical"), ("30", None)):
        one(f"edge-4 no exported value at {api}", apk(tmp, manifest(api, comps=[("receiver", {"name": ".C"}, [flt])])), "ANDROID-EXPORTED-MISSING", sev)
    typed = [("service", {"name": ".S", "foregroundServiceType": "camera"}, [])]
    for api, perms, sev in (("28", [], "high"), ("27", [], None), ("34", [hold], "high"), ("33", [hold], None)):
        one(f"edge-5 a foreground service at {api} with {len(perms)} permission(s)", apk(tmp, manifest(api, perms=perms, comps=typed)), "ANDROID-FGS-PERMISSION-MISSING", sev)
    bits = {"dataSync": 0, "mediaPlayback": 1, "phoneCall": 2, "location": 3, "connectedDevice": 4, "mediaProjection": 5, "camera": 6, "microphone": 7,
            "health": 8, "remoteMessaging": 9, "systemExempted": 10, "mediaProcessing": 13, "specialUse": 30}
    check("edge-5 each service type has its bit", {k: 1 << v for k, v in bits.items()} == {k: v[0] for k, v in AA.FGS_TYPES.items()})
    intel, small = "lib/x86_64/liba.so", {LIB: (elf(0x1000), True)}
    expect("edge-6 a 4 KB x86_64 library", apk(tmp, libs={intel: (elf(0x1000), True)}), {"ANDROID-16KB-PAGE-SIZE": "high"})
    expect("edge-6 x86 alone", apk(tmp, libs={"lib/x86/liba.so": b"x"}), {"ANDROID-64BIT-ABI-MISSING": "high"})
    expect("edge-6 an alignment that is no multiple of 16 KB", apk(tmp, libs={LIB: (elf(0x5000), True)}), {"ANDROID-16KB-PAGE-SIZE": "high"})
    expect("edge-6 the 16 KB rule at target 35", apk(tmp, manifest("35", feats=[{"name": "android.hardware.type.watch"}]), small), {"ANDROID-16KB-PAGE-SIZE": "high"})
    rep = apk(tmp, manifest(None), small)
    check("edge-6 an unknown target does not skip it", "ANDROID-16KB-PAGE-SIZE" in found(rep) and rep.unread, found(rep))
    kept = manifest()
    kept[2][0][1]["maxSdkVersion"] = "28"
    expect("edge-6 an app for Android 9 needs the 64-bit pair", aab(tmp, kept, {"base/lib/armeabi-v7a/liba.so": b"x"}), {"ANDROID-64BIT-ABI-MISSING": "critical"})
    for api, sev in (("30", "critical"), ("29", None)):
        one(f"edge-7 a v1 signature at {api}", apk(tmp, manifest(api), v2=0), "ANDROID-SIGNATURE-V1-ONLY", sev)
        one(f"edge-7 a compressed table at {api}", apk(tmp, manifest(api), extra={"resources.arsc": b"x" * 64}), "ANDROID-RESOURCES-ARSC-ALIGNMENT", sev)
    for pad in range(4):  # one of four name lengths is aligned by chance, and the other three are not
        rep = apk(tmp, align=None, extra={"a" * (pad + 1): (b"", True), "resources.arsc": (b"x" * 64, True)})
        with zipfile.ZipFile(rep.path) as zf, open(rep.path, "rb") as fh:
            off = AA.data_offset(fh, zf.getinfo("resources.arsc")) % 4
        one(f"edge-7 a stored table {off} bytes off", rep, "ANDROID-RESOURCES-ARSC-ALIGNMENT", "critical" if off else None)
    for end in ("DSA", "EC"):
        expect(f"edge-7 a debug certificate in .{end}", apk(tmp, cert={"META-INF/A.SF": b"x", "META-INF/A." + end: signature(b"CN=Android Debug")}), {"ANDROID-DEBUG-CERTIFICATE": "critical"})
    plain, wide = macho(names=[DEFAULTS]), fat(macho(names=[DEFAULTS]), macho(12, signed=False))
    expect("edge-8 one unsigned slice of the app", ipa(tmp, exe=wide), {"APPLE-APP-UNSIGNED": "high"})
    expect("edge-8 one unsigned slice of a framework", ipa(tmp, parts=framework("MyKit", exe=fat(macho(), macho(12, signed=False)))), {"APPLE-FRAMEWORK-UNSIGNED": "critical"})
    for cpu in (0x01000007, 7):
        expect(f"edge-8 CPU {cpu:#x} with no simulator platform", ipa(tmp, parts=framework("MyKit", exe=macho(cpu))), {"APPLE-SIMULATOR-SLICE": "critical"})
    for what, profile in (("an enterprise profile", {"ProvisionsAllDevices": True}), ("a development profile", {"Entitlements": {"get-task-allow": True}})):
        expect(f"edge-9 {what}", ipa(tmp, profile=profile), {"APPLE-NOT-APP-STORE-SIGNED": "critical"})
    expect("edge-9 a profile that cannot be read", ipa(tmp, parts={"embedded.mobileprovision": b"junk"}), {}, unread=True)
    expect("edge-9 a purpose string that is no text", ipa(tmp, {"NSCameraUsageDescription": True}), {"APPLE-5.1.1-MISSING-USAGE-DESCRIPTION": "critical"})
    for at, part in (("PlugIns/W.appex/W", None), ("PlugIns/W.appex/W", b"junk"), ("PlugIns/W.appex/Info.plist", b"junk")):
        ext = extension()
        ext.pop(at) if part is None else ext.update({at: part})
        expect(f"edge-10 {at}, {part}", ipa(tmp, parts=ext), {}, unread=True)
    expect("edge-10 two apps in one file", ipa(tmp, outside={"Payload/B.app/Info.plist": b"x"}), {}, unread=True)
    for category, names in AA.REASON_APIS.items():
        for n in names:
            expect(f"edge-11 {n.decode()}", ipa(tmp, privacy=None, exe=macho(names=[n])), {"APPLE-PRIVACY-MANIFEST-MISSING": "critical"})
    check("edge-11 no name went missing", sorted(map(len, AA.REASON_APIS.values())) == [1, 1, 9, 10], AA.REASON_APIS)
    for n in ("_stat", "_mach_absolute_time", "_NSURLVolumeTotalCapacityKey"):
        expect(f"edge-11 {n}", ipa(tmp, privacy=None, exe=macho(names=[n.encode()])), {"APPLE-PRIVACY-MANIFEST-MISSING": "critical"})
    tree = manifest(None)
    tree[2][0][1]["minSdkVersion"] = "30"
    expect("edge-12 no target means the minimum API level", apk(tmp, tree), {"GOOGLE-TARGET-API": "critical"})
    rep = apk(tmp, manifest("34", feats=[{"name": "android.software.leanback", "required": "false"}]))
    check("edge-12 an optional TV feature gets a note", any("Android TV only" in n for n in rep.notes), rep.notes)
    watch, old = [{"name": "android.hardware.type.watch"}], field(2, field(2, field(1, 1) + field(2, 1)))
    expect("edge-12 a 4 KB bundle setting at target 35", aab(tmp, manifest("35", feats=watch), {"base/" + LIB: elf()}, old), {"ANDROID-16KB-ZIP-ALIGNMENT": "high"})
    fake = field(4, field(1, "http://example.com/x") + field(2, "debuggable") + field(3, "false"))
    real = field(4, field(1, AA.AND) + field(2, "debuggable") + field(3, "true") + field(5, IDS["debuggable"]))
    app = field(5, field(1, field(3, "application") + fake + real))
    sdk = field(5, proto(("uses-sdk", {"targetSdkVersion": "36"}, [])))
    node = AA.parse_proto_xml(field(1, field(3, "manifest") + sdk + app))
    check("edge-13 another namespace cannot hide debuggable", node.kids[1].get("debuggable") == "true", node.kids[1].attrs)
    body = macho(0x01000007, 7)
    fat64 = struct.pack(">II", 0xCAFEBABF, 1) + struct.pack(">IIQQII", 0x01000007, 0, 40, len(body), 0, 0) + body
    expect("edge-14 a 64-bit fat file", ipa(tmp, parts=framework("MyKit", exe=fat64)), {"APPLE-SIMULATOR-SLICE": "critical"})
    check("edge-14 a signed app with no profile gets a note", any("no provisioning profile" in n for n in ipa(tmp).notes))
    kit = framework("MyKit", exe=macho(names=[b"_OBJC_CLASS_$_CLLocationManager"]))
    expect("edge-14 the older location key is enough", ipa(tmp, {"NSLocationAlwaysUsageDescription": "Show stores near you"}, parts=kit), {})


def unread_parts(tmp):
    """Damage inside a part that parses is reported as not read."""
    good = macho(names=[DEFAULTS, b"_OBJC_CLASS_$_UIWebView"], ents={"get-task-allow": True})
    far = struct.pack("<I", 0x7FFFFFFF)
    for name, exe in (
        ("a fat file with no slice", struct.pack(">II", 0xCAFEBABE, 0)), ("a symbol table past the end", good[:48] + far + good[52:]),
        ("no symbol table", good[:32] + struct.pack("<I", 0x99) + good[36:]), ("a signature past the end", good[:88] + far + good[92:]),
        ("damaged entitlements", good.replace(b"</dict>", b"</dixt>")),
    ):
        expect(f"part-1 {name}", ipa(tmp, exe=exe, privacy=None), {}, unread=True)
    broken = b"<?xml version='1.0'?><plist><dict></plist>"
    for at in ("Info.plist", "embedded.mobileprovision"):
        expect(f"part-2 broken XML in {at}", ipa(tmp, parts={at: broken}), {}, unread=True)
    lib = elf(0x1000)
    expect("part-3 a library with no loaded segment", apk(tmp, libs={LIB: (lib[:64] + struct.pack("<I", 6) + lib[68:], True)}), {}, unread=True)


def no_compliance(tmp):
    path = os.path.join(tmp, "b.ipa")
    info = {k: v for k, v in INFO.items() if k != "ITSAppUsesNonExemptEncryption"}
    pack(
        path,
        {
            "Payload/App.app/Info.plist": plistlib.dumps(info),
            "Payload/App.app/App": macho(),
        },
    )
    return path


# ----- files that are damaged, hostile or no app at all -----
def damaged(tmp):
    def run(*args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = AA.main(list(args))
        return code, out.getvalue() + err.getvalue()

    path = os.path.join(tmp, "x.apk")
    pack(path, {"readme.txt": b"hi"})
    code, out = run(path)
    check(
        "bad-1 a ZIP that is no app exits 1",
        code == 1 and "NOT CHECKED" in out and "CLEAR." not in out,
        out,
    )
    with open(path, "wb") as fh:
        fh.write(b"not a zip")
    check("bad-2 a file that is no ZIP exits 1", run(path)[0] == 1)
    check("bad-3 a missing file exits 1", run(os.path.join(tmp, "none.ipa"))[0] == 1)
    check(
        "bad-4 no file and an unknown option exit 1",
        run()[0] == 1 and run("--nope", path)[0] == 1,
    )
    apk(tmp, libs={LIB: (elf(), True)})
    good = os.path.join(tmp, "a.apk")
    check("bad-5 a clean file exits 0", run(good)[0] == 0 and "CLEAR." in run(good)[1])
    check("bad-6 a clean file beside a broken one exits 1", run(good, path)[0] == 1)
    apk(tmp, manifest("30"))
    check("bad-7 a critical finding exits 2", run(good, path)[0] == 2)
    check("bad-7 in any order", run(path, good)[0] == 2)
    code, out = run(good, "--json")
    check("bad-8 JSON carries the finding", code == 2 and '"GOOGLE-TARGET-API"' in out)
    whole = axml(manifest("30", perms=[PERM + "READ_SMS"]))
    silent = []
    for cut in range(0, len(whole), 7):
        rep = apk(tmp, raw=whole[:cut] or b"\0")
        if not rep.unread and "GOOGLE-TARGET-API" not in found(rep):
            silent.append(cut)
    check("bad-9 a manifest cut at any point is never a pass", not silent, silent)
    exe, crashed = macho(names=[DEFAULTS]), []
    for at in range(0, 96):
        rep = ipa(tmp, exe=exe[:at] + b"\xff" + exe[at + 1 :])
        if rep.unread and not all(isinstance(u, str) for u in rep.unread):
            crashed.append(at)
    check("bad-10 a damaged app binary never stops the audit", not crashed, crashed)
    rep = apk(
        tmp,
        manifest(perms=[PERM + "READ_SMS"]),
        libs={"lib/arm64-v8a/\x1b[2Jx.so": (elf(0x1000), True)},
    )
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        AA.show(rep)
    check(
        "bad-11 a control character in a name is not printed",
        "\x1b" not in out.getvalue() and "ANDROID-16KB-PAGE-SIZE" in out.getvalue(),
    )
    deep = ("a", {}, [])
    for _ in range(250):
        deep = ("a", {}, [deep])
    expect(
        "bad-12 a manifest nested too deeply is not a pass",
        aab(tmp, ("manifest", {}, [deep])),
        {},
        unread=True,
    )


def hostile():
    """Small files made to hang or crash the audit. Each one ends as not read, in a moment."""
    with tempfile.TemporaryDirectory() as tmp:
        nest = "x"
        for _ in range(60):
            nest = [nest, nest]
        check("a nested list is no SDK name and is never printed", AA.word(nest) == "" and AA.word("iphoneos26.0") == "iphoneos26.0", "")
        raw = struct.pack("<iiHHHHHH", -1, 0, 20, 0, 65535, 0, 0, 0)
        node = struct.pack("<HHIii", 0x0102, 16, 16 + len(raw), 0, -1) + raw
        data = struct.pack("<HHI", 3, 8, 8 + len(node)) + node
        try:
            AA.parse_axml(data)
            got = "read"
        except AA.Unread as exc:
            got = str(exc)
        check("an element that claims more attributes than it holds", "damaged element" in got, got)
        body = b"".join(struct.pack("<I", 0) for _ in range(400)) + struct.pack("<H", 400) + b"a\0" * 400
        pool = struct.pack("<HHIIIIII", 1, 28, 28 + len(body), 400, 0, 0, 28 + 1600, 0) + body
        try:
            AA.parse_axml(struct.pack("<HHI", 3, 8, 8 + len(pool)) + pool)
            got = "read"
        except AA.Unread as exc:
            got = str(exc)
        check("strings that overlap in the manifest", "overlap" in got, got)
        path = os.path.join(tmp, "twice.apk")
        write_sample(path, {})
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with zipfile.ZipFile(path, "a") as zf:
                zf.writestr("AndroidManifest.xml", "x")
        rep = AA.audit(path)
        check("a name that is in the archive twice is not read as a pass", any("twice" in u for u in rep.unread), rep.unread)
        code = (
            "import importlib.util, sys, time\n"
            "s = importlib.util.spec_from_file_location('a', sys.argv[1])\n"
            "m = importlib.util.module_from_spec(s)\n"
            "s.loader.exec_module(m)\n"
            "m.audit = lambda p: time.sleep(60)\n"
            "sys.exit(m.main(['--json', 'one.ipa', 'two.ipa']))\n"
        )
        env = dict(os.environ, APP_STORE_ARTIFACT_SECONDS="1")
        run = subprocess.run([sys.executable, "-c", code, os.path.join(HERE, "artifact-audit.py")], capture_output=True, text=True, env=env, timeout=50)
        late = [r["not_read"] for r in json.loads(run.stdout or "[]")]
        check("an audit that takes too long names each file and is no pass", run.returncode == 1 and len(late) == 2 and all("longer than 1 seconds" in n[0] for n in late), run)


def rewrite(path, change):
    """Changes the bytes of a finished archive."""
    with open(path, "rb") as fh:
        data = change(fh.read())
    with open(path, "wb") as fh:
        fh.write(data)


def decoys(tmp):
    """Files built so that a careless reader calls them clean. Each one holds a real problem or hides a part."""
    debug = {"ANDROID-DEBUGGABLE-RELEASE": "critical"}
    bad = axml(manifest(app={"debuggable": "true"}))
    for name, extra in (("an iOS app", {"Payload/App.app/Info.plist": plistlib.dumps(INFO), "Payload/App.app/App": macho(names=[DEFAULTS])}),
                        ("a bundle", {"BundleConfig.pb": b"", "base/manifest/AndroidManifest.xml": proto(manifest())})):
        rep = apk(tmp, raw=bad, extra=extra)
        check(f"decoy-1 an APK that also holds {name}", found(rep).get("ANDROID-DEBUGGABLE-RELEASE") == "critical" and rep.unread, found(rep))
    expect("decoy-2 debuggable written as the number 1", apk(tmp, manifest(app={"debuggable": "1"})), debug)
    expect("decoy-2 debuggable written as the text TRUE", apk(tmp, manifest(app={"debuggable": "TRUE"})), debug)
    expect("decoy-2 debuggable written as the number 0", apk(tmp, manifest(app={"debuggable": "0"})), {})
    plain = AA.Node("application")
    for value, rank in (("false", 0), ("false", 1), ("true", 2), ("false", 2)):
        plain.put("debuggable", value, rank)
    check("decoy-3 a value without a resource ID does not hide the real one", plain.get("debuggable") == "true", plain.attrs)
    expect("decoy-4 a manifest that is cut off", apk(tmp, raw=bad[:-24]), {}, unread=True)
    short = bytearray(bad[:-24])
    short[4:8] = struct.pack("<I", len(short))
    expect("decoy-4 a manifest whose last element never ends", apk(tmp, raw=bytes(short)), {}, unread=True)

    def split(text, compiled):
        """A bundle manifest whose text and compiled value of debuggable differ."""
        item = compiled if isinstance(compiled, bytes) else field(7, field(8, compiled))
        el = field(4, field(1, AA.AND) + field(2, "debuggable") + field(3, text) + field(5, IDS["debuggable"]) + field(6, item))
        return field(1, field(3, "manifest") + field(5, proto(("uses-sdk", {"targetSdkVersion": "36"}, []))) + field(5, field(1, field(3, "application") + el)))

    both = ("manifest", {}, [("uses-sdk", {"targetSdkVersion": "36"}, []), ("uses-sdk", {"targetSdkVersion": "30"}, []), ("application", {}, [])])
    expect("decoy-4 two uses-sdk elements", apk(tmp, both), {}, unread=True)
    pool = struct.unpack_from("<I", bad, 12)[0]
    twice = bad[:4] + struct.pack("<I", len(bad) + pool) + bad[8:8 + pool] + bad[8:]
    expect("decoy-4 two lists of names", apk(tmp, raw=twice), {}, unread=True)
    for text, value, want in (("false", 1, debug), ("true", 0, {})):
        expect(f"decoy-5 a bundle that says {text} and compiles to {value}", aab(tmp, libs={"base/manifest/AndroidManifest.xml": split(text, value)}), want)
    main = "base/manifest/AndroidManifest.xml"
    expect("decoy-5 a bundle that says false and compiles to the text true", aab(tmp, libs={main: split("false", field(2, field(1, "true")))}), debug)
    expect("decoy-5 a bundle that says false and refers to a resource", aab(tmp, libs={main: split("false", field(1, field(2, 9)))}), {}, unread=True)
    more = {"extra/manifest/AndroidManifest.xml": proto(manifest(app={"debuggable": "true"}, perms=[PERM + "READ_SMS"]))}
    expect("decoy-6 a feature module counts as the app", aab(tmp, libs=more), dict(debug, **{"GOOGLE-PERM-SMS-CALLLOG": "high"}))
    expect("decoy-6 one that cannot be read is no pass", aab(tmp, libs={"extra/manifest/AndroidManifest.xml": b"junk"}), {}, unread=True)
    expect("decoy-7 a signature with one byte", aab(tmp, cert={"META-INF/A.SF": b"x", "META-INF/A.RSA": b"0"}), {}, unread=True)
    left = {"META-INF/A.RSA": signature(b"CN=Example")}
    expect("decoy-7 a signature with no .SF file signs nothing", aab(tmp, cert=left), {"ANDROID-ARTIFACT-UNSIGNED": "high"})
    expect("decoy-7 and one left by a library is no problem", apk(tmp, extra={"META-INF/B.DSA": b"junk"}), {})
    expect("decoy-7 a debug certificate in wide text", aab(tmp, cert={"META-INF/A.SF": b"x", "META-INF/A.RSA": signature("Android Debug".encode("utf-16-be"))}),
           {"ANDROID-DEBUG-CERTIFICATE": "critical"})
    for name in ("a/../AndroidManifest.xml", "./AndroidManifest.xml", "/AndroidManifest.xml", "a//b", "x\x1b[31m.txt"):
        expect(f"decoy-8 the file name {name!r}", apk(tmp, extra={name: b"x"}), {}, unread=True)
    expect("decoy-8 a name with accents and spaces is fine", apk(tmp, extra={"assets/Caf\u00e9 \u65e5\u672c.txt": b"x"}), {})
    expect("decoy-8 the icon file of a Mac folder is fine", apk(tmp, extra={"assets/Icon" + chr(13): b"x"}), {})
    path = os.path.join(tmp, "renamed.apk")
    with zipfile.ZipFile(path, "w") as zf:
        for name, other, data in (("AndroidManifest.xml", "assets/x", bad), ("assets/other", "AndroidManifest.xml", axml(manifest()))):
            info = zipfile.ZipInfo(name)
            extra = bytes([1]) + struct.pack("<I", zlib.crc32(name.encode())) + other.encode()
            info.extra = struct.pack("<HH", 0x7075, len(extra)) + extra
            zf.writestr(info, data)
    rep = AA.audit(path, BEFORE)
    check("decoy-8 a second name that swaps the manifest", rep.unread or "ANDROID-DEBUGGABLE-RELEASE" in found(rep), found(rep))
    expect("decoy-8 a name that is far too long", apk(tmp, extra={"a" * 2000: b"x"}), {}, unread=True)

    path = apk(tmp, extra={"classes.dex": (b"ORIGINAL", True)}).path
    rewrite(path, lambda d: d.replace(b"ORIGINAL", b"REPLACED"))
    expect("decoy-9 a part that does not match its checksum", AA.audit(path, BEFORE), {}, unread=True)
    path = os.path.join(tmp, "bz.apk")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_BZIP2) as zf:
        zf.writestr("AndroidManifest.xml", axml(manifest()))
    expect("decoy-9 a compression the stores do not take", AA.audit(path, BEFORE), {}, unread=True)
    path = aab(tmp).path
    rewrite(path, lambda d: d.replace(b"PK\x01\x02\x14\x00\x14\x00\x00\x00", b"PK\x01\x02\x14\x00\x14\x00\x01\x00", 1).replace(b"PK\x01\x02\x14\x03\x14\x00\x00\x00", b"PK\x01\x02\x14\x03\x14\x00\x01\x00", 1))
    rep = AA.audit(path, BEFORE)
    check("decoy-9 an encrypted part", any("encrypted" in u for u in rep.unread), rep.unread)

    old, sim = macho(names=[b"_OBJC_CLASS_$_UIWebView"]), macho(platform=7)
    web, slices = {"IONIC-UIWEBVIEW-DEPRECATED": "critical"}, {"APPLE-SIMULATOR-SLICE": "critical"}
    expect("decoy-10 old code in a helper program", ipa(tmp, parts={"tools/helper": old}), web)
    expect("decoy-10 simulator code under a Swift library name", ipa(tmp, parts={"Frameworks/libswiftX.dylib": sim}), slices)
    expect("decoy-10 old code in a plug-in bundle", ipa(tmp, parts={"PlugIns/A.bundle/A": old}), web)
    expect("decoy-10 a Java class is no app binary", ipa(tmp, parts={"a.class": b"\xca\xfe\xba\xbe\0\0\0\x41" + b"x" * 40}), {})
    hidden = framework("Kit")
    hidden["Frameworks/Kit.framework/Info.plist"] = plistlib.dumps({"CFBundleExecutable": "Gone"})
    expect("decoy-11 a framework that names a missing binary and holds another", ipa(tmp, parts=hidden), {}, unread=True)
    expect("decoy-12 a signature that signs nothing", ipa(tmp, exe=macho(names=[DEFAULTS], code=0xFADE0C01)), {}, unread=True)
    expect("decoy-12 get-task-allow behind 80 other entries", ipa(tmp, exe=macho(names=[DEFAULTS], ents={"get-task-allow": True}, more=80)),
           {"APPLE-NOT-APP-STORE-SIGNED": "critical"})
    gone = b"_start" + bytes(1) + DEFAULTS
    blank = macho(names=[DEFAULTS]).replace(gone, bytes(len(gone)))
    expect("decoy-12 a binary whose names were removed", ipa(tmp, exe=blank), {}, unread=True)
    stub = macho(names=[DEFAULTS], kind=6).replace(gone, bytes(len(gone)))
    expect("decoy-12 the empty library Xcode leaves for a static framework", ipa(tmp, parts=framework("Kit", exe=stub)), {})
    undeclared = {"APPLE-PRIVACY-MANIFEST-MISSING": "critical"}
    for name, names in (("new", bytes(1) + DEFAULTS + bytes(1)), ("old", b"@" + DEFAULTS + bytes(1) + b"Q")):
        expect(f"decoy-12 an import that only the {name} loader list names", ipa(tmp, exe=macho(binds=(name, names)), privacy=None), undeclared)
    spare = struct.pack(">II", 0, 36)
    two = macho(names=[DEFAULTS], ents={"get-task-allow": True}, more=1).replace(spare * 2, spare + struct.pack(">II", 4, 44), 1)
    expect("decoy-12 entitlements in a second place", ipa(tmp, exe=two), {}, unread=True)
    one, two = macho(), macho(12)
    both = struct.pack(">II", 0xCAFEBABE, 2) + struct.pack(">IIIII", 0x0100000C, 0, 48, len(one), 0) * 2 + one + two
    expect("decoy-13 two CPU types in the same bytes", ipa(tmp, exe=both), {}, unread=True)

    archive = struct.pack(">12I", 0xCAFEBABE, 2, 0x0100000C, 0, 48, 8, 0, 12, 0, 48, 8, 0) + b"!<arch>."
    expect("decoy-13 a static library for two CPU types", ipa(tmp, parts={"libx.a": archive}), {})
    expect("decoy-13 iOS 11 with no platform name", ipa(tmp, {"MinimumOSVersion": "11.0", "DTPlatformName": ""}), {"APPLE-MIN-DEPLOYMENT-TARGET-IOS13": "critical"})
    for name, blob in (("many starts and no end", b"<?xml" * 200000), ("two lists", plistlib.dumps({"ProvisionedDevices": ["x"]}) + plistlib.dumps({}))):
        start = time.monotonic()
        rep = ipa(tmp, parts={"embedded.mobileprovision": blob})
        check(f"decoy-14 a profile with {name}", rep.unread and time.monotonic() - start < 10, rep.unread)
    try:
        AA.weigh({"a": ["x" * (1 << 20)] * 100})
        check("decoy-15 a list that grows far past its file", False)
    except AA.Unread:
        check("decoy-15 a list that grows far past its file", True)
    check("decoy-16 a very long line is cut", len(AA.clean("x" * 99999)) < 3000)
    good = apk(tmp).path
    for value in ("9" * 400, "99999999999", "0", "abc"):
        run = subprocess.run([sys.executable, os.path.join(HERE, "artifact-audit.py"), good], capture_output=True, text=True, env=dict(os.environ, APP_STORE_ARTIFACT_SECONDS=value))
        check(f"decoy-17 a time limit of {value[:12]}", run.returncode == 0 and "CLEAR" in run.stdout, run.stderr[-200:])
    run = subprocess.run([sys.executable, os.path.join(HERE, "artifact-audit.py"), good, "-h"], capture_output=True, text=True)
    check("decoy-17 a help option among files does not pass them", run.returncode == 1, run.returncode)


def release_audit():
    """release-audit.py --artifact. The built file adds findings and can only raise a severity."""
    path = os.path.join(HERE, "release-audit.py")
    spec = importlib.util.spec_from_file_location("release_audit", path)
    ra = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ra)
    with tempfile.TemporaryDirectory() as tmp:
        bad, other = os.path.join(tmp, "b.apk"), os.path.join(tmp, "o.aab")
        write_sample(bad, {"testOnly": "true"})
        with zipfile.ZipFile(other, "w") as zf:
            zf.writestr("a.txt", "x")
        sys.argv, old = ["release-audit.py", tmp, "--artifact=" + bad], sys.argv
        with contextlib.redirect_stderr(io.StringIO()):
            code = ra.main()
        sys.argv = old
        check("release audit stops on an option it does not know", code == 1, code)
        got, problems = ra.audit_built([bad, other])
        check("release audit reads the built file", [f["id"] for f in got] == ["ANDROID-TEST-ONLY-BUILD"], got)
        check("release audit names a file it could not read", len(problems) == 1 and "o.aab" in problems[0], problems)
        status, code = ra.decide_status(got, [])
        check("a critical built file blocks the release", code == 2, (status, code))
        status, code = ra.decide_status([], problems)
        check("an unread built file is an incomplete audit", code == 3, (status, code))
        out = io.StringIO()
        sys.argv, old = ["release-audit.py", tmp, "--artifact", os.path.join(tmp, "none.ipa")], sys.argv
        with contextlib.redirect_stderr(out):
            code = ra.main()
        sys.argv = old
        check("a built file that is not there stops the audit", code == 1 and "is not a file" in out.getvalue(), out.getvalue())
    low = {"id": "X-1", "severity": "high", "title": "a", "fix": ""}
    top = dict(low, severity="critical")
    for first, more, want in (([low], [top], "critical"), ([top], [low], "critical"), ([], [low], "high")):
        check(f"one finding per ID, {want} stays", [f["severity"] for f in ra.merge_findings(first, more)] == [want])


def main():
    hostile()
    release_audit()
    with tempfile.TemporaryDirectory() as tmp:
        for part in (android, sixteen_kb, ios, ios_bundles, edges, unread_parts, damaged, decoys):
            part(tmp)
    bad = results.count(False)
    print(f"test-artifact-audit: {results.count(True)} passed, {bad} failed")
    return 1 if bad or not results else 0


if __name__ == "__main__":
    sys.exit(main())
