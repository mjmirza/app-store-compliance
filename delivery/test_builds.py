"""Source identity, build host guards and signed-artifact checks. Signing tools are replaced."""
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

import builds
from jdk import JDK

TEAM = "TEAM123456"


class FolderTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()


class ProcessTests(unittest.TestCase):
    def test_exit_code_and_streams(self):
        result = builds.run([sys.executable, "-c", "import sys; print('out'); sys.exit(3)"])
        self.assertEqual((result.returncode, result.stdout.strip()), (3, b"out"))
        with self.assertRaisesRegex(ValueError, "終了コード 3"):
            builds.checked([sys.executable, "-c", "raise SystemExit(3)"])

    def test_timeout_raises(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            builds.run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.2)


class SourceDigestTests(FolderTestCase):
    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
                       cwd=self.folder, check=True, capture_output=True)

    def test_every_kind_of_change_moves_the_digest(self):
        self.git("init", "-q")
        tracked = self.folder / "main.txt"
        tracked.write_text("one")
        self.git("add", ".")
        self.git("commit", "-qm", "first")
        seen = [builds.git_source(self.folder)]
        self.assertEqual(builds.git_source(self.folder), seen[0])
        for change in (lambda: tracked.write_text("two"),
                       lambda: (self.folder / "new.txt").write_text("new"),
                       lambda: (self.folder / "new.txt").write_text("newer"),
                       lambda: (self.folder / "link").symlink_to("main.txt"),
                       tracked.unlink):
            change()
            seen.append(builds.git_source(self.folder))
        self.assertEqual(len(set(seen)), len(seen))

    def test_folder_outside_git_is_refused(self):
        with patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.folder.parent)}):
            with self.assertRaisesRegex(ValueError, "Git管理下"):
                builds.git_source(self.folder)

    def test_tree_digest_covers_names_and_contents(self):
        (self.folder / "a").write_text("1")
        first = builds.tree_digest(self.folder)
        (self.folder / "a").rename(self.folder / "b")
        second = builds.tree_digest(self.folder)
        (self.folder / "b").write_text("2")
        self.assertEqual(len({first, second, builds.tree_digest(self.folder)}), 3)


class BuildHostTests(FolderTestCase):
    def host(self, processes=b"", pressure=b"1\n", ps_code=0):
        def run(argv, *args, **kwargs):
            if argv[0] == "sysctl":
                return subprocess.CompletedProcess(argv, 0, pressure, b"")
            return subprocess.CompletedProcess(argv, ps_code, processes, b"")

        with (patch.dict(os.environ, {"TMPDIR": str(self.folder)}),
              patch("builds.run", side_effect=run),
              patch("builds.shutil.which", return_value="/usr/sbin/sysctl"),
              patch("builds.os.uname", return_value=Mock(sysname="Darwin")),
              patch("builds.shutil.disk_usage", return_value=Mock(free=builds.BUILD_FREE_BYTES))):
            with builds.build_host(self.folder):
                return True

    def test_idle_host_and_gradle_daemon_are_allowed(self):
        self.assertTrue(self.host(b"/bin/zsh zsh\njava java org.gradle.launcher.daemon.bootstrap.GradleDaemon\n"))

    def test_running_builds_block(self):
        for line in (b"/usr/bin/xcodebuild xcodebuild archive", b"ninja ninja -C out",
                     b"java java org.gradle.wrapper.GradleWrapperMain assemble",
                     b"dart dart flutter_tools.snapshot build ipa"):
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, "実行中のビルド"):
                self.host(line)
        with self.assertRaisesRegex(ValueError, "実行中のビルド"):
            self.host(ps_code=1)

    def test_memory_pressure_blocks(self):
        with self.assertRaisesRegex(ValueError, "メモリプレッシャー"):
            self.host(pressure=b"4\n")

    def test_lock_is_exclusive_and_released(self):
        path = self.folder / "lock"
        with builds.lock(path):
            with self.assertRaisesRegex(ValueError, "実行中"):
                with builds.lock(path):
                    pass
        with builds.lock(path):
            pass

    def test_missing_output_folder_is_measured_on_its_parent(self):
        self.assertEqual(builds.disk_for(self.folder / "not" / "yet")[0], self.folder)

    def test_unmounted_volume_is_not_measured_as_the_system_disk(self):
        with self.assertRaises(FileNotFoundError):
            builds.disk_for("/Volumes/storegate-no-such-volume/out")


class BuildCommandTests(unittest.TestCase):
    def commands(self, **target):
        return builds.build_commands({"repo": "/repo"}, target)

    def test_xcode_archives_then_exports(self):
        target = {"build_method": "xcode", "project": "A.xcodeproj", "scheme": "A", "platform": "ios",
                  "archive": "A.xcarchive", "export_options": "options.plist", "export_path": "out"}
        archive, export = self.commands(**target)
        self.assertIn("generic/platform=iOS", archive)
        self.assertEqual(archive[-1], "archive")
        self.assertIn("-exportArchive", export)
        self.assertIn("generic/platform=macOS", self.commands(**{**target, "platform": "macos"})[0])

    def test_gradle_and_flutter(self):
        self.assertEqual(self.commands(build_method="gradle"), [["/repo/gradlew", ":app:bundleRelease"]])
        command = ["flutter", "build", "appbundle"]
        self.assertEqual(self.commands(build_method="flutter", build_command=command), [command])
        with self.assertRaisesRegex(ValueError, "Flutter"):
            self.commands(build_method="flutter")
        with self.assertRaisesRegex(ValueError, "CI成果物"):
            self.commands(build_method="ci")


class AndroidArtifactTests(FolderTestCase):
    ENTRIES = ("base/manifest/AndroidManifest.xml", "base/dex/classes.dex")

    def setUp(self):
        super().setUp()
        self.target = {"platform": "android", "signer_sha256": "AB:CD", "bundletool": "bundletool.jar"}
        self.jdk = JDK(self.folder, "17.0.1", "aarch64", "target")

    def aab(self, entries=ENTRIES, name="app.aab"):
        path = self.folder / name
        with zipfile.ZipFile(path, "w") as bundle:
            for entry in entries:
                bundle.writestr(entry, "x")
        return path

    def identity(self, path, verified=b"jar verified.", certificate=b"SHA256: AB:CD", during=None):
        manifest = (b'<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="com.example.app" '
                    b'android:versionName="1.2" android:versionCode="7">'
                    b'<uses-sdk android:targetSdkVersion="36"/><application/></manifest>')

        def checked(argv, *args, **kwargs):
            tool = Path(argv[0]).name
            if tool == "java":
                if during:
                    during()
                return manifest
            return verified if tool == "jarsigner" else certificate

        with patch("builds.resolve_jdk", return_value=self.jdk), patch("builds.checked", side_effect=checked):
            return builds.file_identity(path, self.target)

    def test_identity_of_a_signed_bundle(self):
        path = self.aab()
        artifact = self.identity(path)
        self.assertEqual(artifact[:4], ("com.example.app", "1.2", "7", "36"))
        self.assertEqual(artifact.sha256, builds.digest(path))

    def test_bundle_shape(self):
        with self.assertRaisesRegex(ValueError, "登録するか"):
            self.identity(self.folder / "missing.aab")
        for message, path in (("Release AAB", self.aab(name="app.apk")),
                              ("マニフェストがありません", self.aab(("base/dex/classes.dex",), "a.aab")),
                              ("実行コード", self.aab(("base/manifest/AndroidManifest.xml",), "b.aab"))):
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                self.identity(path)
        self.target["required_entries"] = ["base/assets/model.bin"]
        with self.assertRaisesRegex(ValueError, "同梱ファイル"):
            self.identity(self.aab())

    def test_signature_and_certificate(self):
        path = self.aab()
        for output in (b"jar is unsigned.", b"jar verified. This jar contains unsigned entries"):
            with self.subTest(output=output), self.assertRaisesRegex(ValueError, "署名をすべて"):
                self.identity(path, verified=output)
        for certificate in (b"SHA256: 12:34", b"", b"SHA256: AB:CD\nSHA256: 12:34"):
            with self.subTest(certificate=certificate), self.assertRaisesRegex(ValueError, "指紋"):
                self.identity(path, certificate=certificate)
        del self.target["signer_sha256"]
        with self.assertRaisesRegex(ValueError, "指紋"):
            self.identity(path)

    def test_bundletool_is_required(self):
        del self.target["bundletool"]
        with self.assertRaisesRegex(ValueError, "bundletool"):
            self.identity(self.aab())

    def test_artifact_replaced_during_inspection_is_refused(self):
        path = self.aab()
        with self.assertRaisesRegex(ValueError, "検査中に成果物が変更"):
            self.identity(path, during=lambda: path.write_bytes(b"other"))


class AppleArtifactTests(FolderTestCase):
    def setUp(self):
        super().setUp()
        self.target = {"platform": "ios", "team_id": TEAM}
        self.archive = self.folder / "App.xcarchive"
        self.app = self.archive / "Products/Applications/App.app"
        self.app.mkdir(parents=True)
        self.values = {"CFBundleIdentifier": "com.example.app", "CFBundleShortVersionString": "1.2",
                       "CFBundleVersion": "7", "DTSDKName": "iphoneos26.0"}
        self.signature = f"Authority=Apple Distribution: Example ({TEAM})\nTeamIdentifier={TEAM}\n"
        self.sandbox = True

    def identity(self, path=None):
        plist = self.app / ("Contents/Info.plist" if self.target["platform"] == "macos" else "Info.plist")
        plist.parent.mkdir(exist_ok=True)
        plist.write_bytes(plistlib.dumps(self.values))
        entitlements = plistlib.dumps({"com.apple.security.app-sandbox": self.sandbox})
        with (patch("builds.checked", side_effect=lambda argv, *a, **k:
                    self.signature.encode() if "-dv" in argv else b""),
              patch("builds.run", return_value=subprocess.CompletedProcess([], 0, entitlements, b""))):
            return builds.file_identity(path or self.archive, self.target)

    def test_distribution_signed_archive(self):
        artifact = self.identity()
        self.assertEqual(artifact[:4], ("com.example.app", "1.2", "7", "iphoneos26.0"))
        self.assertEqual(artifact.manifests, {})

    def test_development_or_foreign_signature_is_refused(self):
        for signature in (f"Authority=Apple Development: Dev\nTeamIdentifier={TEAM}\n",
                          "Authority=Apple Distribution: Other\nTeamIdentifier=OTHER00000\n",
                          f"Authority=Apple Distribution: Example\nTeamIdentifier={TEAM}X\n"):
            self.signature = signature
            with self.subTest(signature=signature), self.assertRaisesRegex(ValueError, "配布用署名"):
                self.identity()

    def test_sdk_must_match_platform(self):
        self.values["DTSDKName"] = "iphonesimulator26.0"
        with self.assertRaisesRegex(ValueError, "SDK"):
            self.identity()

    def test_mac_requires_sandbox(self):
        self.target["platform"] = "macos"
        self.values["DTSDKName"] = "macosx26.0"
        self.signature = f"Authority=3rd Party Mac Developer Application: Example\nTeamIdentifier={TEAM}\n"
        self.assertEqual(self.identity().sdk, "macosx26.0")
        self.sandbox = False
        with self.assertRaisesRegex(ValueError, "Sandbox"):
            self.identity()

    def test_required_entry_may_not_point_outside_the_app(self):
        (self.folder / "outside").write_text("x")
        (self.app / "model").symlink_to(self.folder / "outside")
        for entry in ("model", "absent", "../../../../outside"):
            self.target["required_entries"] = [entry]
            with self.subTest(entry=entry), self.assertRaisesRegex(ValueError, "同梱ファイル"):
                self.identity()

    def test_archive_must_hold_exactly_one_app(self):
        (self.app.parent / "Second.app").mkdir()
        with self.assertRaisesRegex(ValueError, "一意"):
            self.identity()

    def test_unsupported_formats(self):
        package = self.folder / "App.pkg"
        package.write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "提出形式"):
            self.identity(package)
        with self.assertRaisesRegex(ValueError, "Xcodeアーカイブ"):
            self.identity(self.folder)

    def test_package_from_another_team_is_not_expanded(self):
        self.target["platform"] = "macos"
        package = self.folder / "App.pkg"
        package.write_bytes(b"x")
        with patch("builds.checked", return_value=b"Mac Installer Distribution: Other (OTHER00000)") as checked:
            with self.assertRaisesRegex(ValueError, "配信チーム"):
                builds.file_identity(package, self.target)
        self.assertEqual(checked.call_count, 1)


if __name__ == "__main__":
    unittest.main()
