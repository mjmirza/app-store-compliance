"""What this Mac needs before it can sign an Apple store build: an Apple sign-in in Xcode that still works, and the
certificates. Read-only. Names of people, addresses and keys are never returned or saved."""
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ACCOUNTS = "XcodeのSettings → Apple Accounts"
CERTIFICATES = f"{ACCOUNTS} で自分のアカウントとチームの行を選び、Manage Certificates… を押す。左下の「＋」から "
SIGN_IN = {
    "name": "sign_in", "title": "XcodeのApple Accountへのサインイン",
    "what": "XcodeがAppleに問い合わせて、ストア用の署名に使うプロファイルを受け取るためのサインインです。時間がたつと切れることがあります。",
    "next": f"{ACCOUNTS} で、自分のアカウントにサインインし直す。パスワードはチャットに書かない。"}
DISTRIBUTION = {
    "name": "distribution", "title": "Apple Distribution証明書",
    "what": "ストアに出すアプリ本体に「この開発者が作った本物」と示す署名をするための証明書です。",
    "next": CERTIFICATES + "Apple Distribution を選び、一覧に増えたら Done を押す。"}
INSTALLER = {
    "name": "installer", "title": "Mac Installer Distribution証明書",
    "what": "Mac App Storeに送るインストーラ（.pkg）に署名するための証明書です。アプリ本体用のApple Distributionとは別で、iPhone版には要りません。",
    "next": CERTIFICATES + "Mac Installer Distribution を選び、一覧に増えたら Done を押す。"}
NAMES = {"distribution": ("Apple Distribution", "iPhone Distribution"),
         "installer": ("3rd Party Mac Developer Installer", "Mac Installer Distribution")}
# xcodebuild's own wording (read from Xcode 27 on 2026-12-18 signed out, and on 2026-12-19 signed in).
SIGNED_OUT = re.compile(r"Your session has expired|Failed to log in with account")
SIGNED_IN = re.compile(r"App Store Connect team IDs for account [^\n]*\(\s*\n([^)]*)\)")
TEAM = re.compile(r"\b[A-Z0-9]{10}\b")
PROBE_ID = "com.example.launchtower.signincheck"


def certificates():
    """{"distribution": {team, ...}, "installer": {team, ...}} for the valid identities on this Mac, or None when unreadable."""
    try:
        listed = subprocess.run(["security", "find-identity", "-v"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if listed.returncode:
        return None
    return {kind: {team for name in names for team in re.findall(rf'"{re.escape(name)}: [^"\n]*\(([A-Z0-9]{{10}})\)"', listed.stdout)}
            for kind, names in NAMES.items()}


def read_sign_in(output, log, team):
    """"missing" when Xcode said the sign-in no longer works, "ok" when it read the teams, else "unknown"."""
    if SIGNED_OUT.search(output) or SIGNED_OUT.search(log):
        return "missing"
    read = SIGNED_IN.search(log)
    teams = set(TEAM.findall(read[1])) if read else set()
    return "ok" if teams and (not team or team in teams) else "unknown"


def sign_in(team):
    """Ask Xcode to export an empty app. It reads the account before it looks for profiles and always stops there: the ID is
    made up and nothing may be created in the developer account. Takes about 15 seconds and uses the network."""
    with tempfile.TemporaryDirectory() as name:
        base = Path(name).resolve()
        archive = base / "Check.xcarchive"
        contents = archive / "Products/Applications/Check.app/Contents"
        (contents / "MacOS").mkdir(parents=True)
        try:
            shutil.copyfile("/usr/bin/true", contents / "MacOS/Check")
        except OSError:
            return "unknown"
        (contents / "MacOS/Check").chmod(0o755)
        version = {"CFBundleIdentifier": PROBE_ID, "CFBundleShortVersionString": "1.0", "CFBundleVersion": "1"}
        for path, data in (
                (contents / "Info.plist", {**version, "CFBundleExecutable": "Check", "CFBundleName": "Check", "CFBundlePackageType": "APPL",
                                           "LSMinimumSystemVersion": "13.0", "CFBundleSupportedPlatforms": ["MacOSX"]}),
                (archive / "Info.plist", {"ArchiveVersion": 2, "CreationDate": datetime.now(), "Name": "Check", "SchemeName": "Check",
                                          "ApplicationProperties": {**version, "ApplicationPath": "Applications/Check.app",
                                                                    "Architectures": ["arm64"], "SigningIdentity": ""}}),
                (base / "options.plist", {"method": "app-store-connect", "destination": "export", "signingStyle": "automatic",
                                          **({"teamID": team} if team else {})})):
            path.write_bytes(plistlib.dumps(data))
        try:
            done = subprocess.run(
                ["xcodebuild", "-exportArchive", "-archivePath", str(archive), "-exportOptionsPlist", str(base / "options.plist"),
                 "-exportPath", str(base / "out")], capture_output=True, text=True, errors="replace", timeout=120, cwd=base)
        except (OSError, subprocess.TimeoutExpired):
            return "unknown"
        output = done.stdout + done.stderr
        log = ""
        # Xcode keeps its own log of the export, with the account in it. Read it and remove it.
        if made := re.search(r'Created bundle at path "([^"\n]*/Check_[^"/\n]*\.xcdistributionlogs)"', output):
            folder = Path(made[1])
            try:
                log = (folder / "IDEDistribution.verbose.log").read_text(errors="replace")
            except OSError:
                pass
            shutil.rmtree(folder, ignore_errors=True)
        return read_sign_in(output, log, team)


def automatic(options):
    """Whether these export options let Xcode fetch the profile. Manual signing names its own and needs no sign-in."""
    try:
        return plistlib.loads(Path(options).read_bytes()).get("signingStyle") != "manual"
    except (TypeError, OSError, ValueError, AttributeError, plistlib.InvalidFileException):
        return True


def checks(platforms, team=None, *, ask_apple=True):
    """One row for each thing signing needs, with what it is and how to get it. [] away from a Mac with Xcode."""
    platforms = set(platforms) & {"ios", "macos"}
    if not platforms or sys.platform != "darwin" or not shutil.which("xcodebuild"):
        return []
    held = certificates()
    rows = []
    if ask_apple:
        rows.append({**SIGN_IN, "state": sign_in(team), "platforms": sorted(platforms)})
    for item, needed in ((DISTRIBUTION, platforms), (INSTALLER, platforms & {"macos"})):
        if needed:
            teams = None if held is None else held[item["name"]]
            state = "unknown" if teams is None else "ok" if (team in teams if team else teams) else "missing"
            rows.append({**item, "state": state, "platforms": sorted(needed)})
    return rows


def missing(rows, platform):
    return [row for row in rows if row["state"] == "missing" and platform in row["platforms"]]


def steps(rows, platform):
    """The missing things as steps for the person, in the form `autopilot.handoff` reads."""
    return [{"code": "mac_setup", "title": row["title"], "owner": "owner", "state": "waiting",
             "reason": f"{row['title']}がないか、切れています。{row['what']}" if row["name"] == "sign_in" else
                       f"{row['title']}が、このMacにありません。{row['what']}",
             "resume_when": row["next"]} for row in missing(rows, platform)]
