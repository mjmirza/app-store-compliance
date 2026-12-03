#!/usr/bin/env python3
"""Tests for build-directory-plugin.py and the committed directory/app-store-compliance folder."""

import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
spec = importlib.util.spec_from_file_location(
    "bdp", os.path.join(HERE, "build-directory-plugin.py")
)
bdp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bdp)
COMMITTED = os.path.join(ROOT, bdp.TARGET)


def run(*argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = bdp.main(list(argv))
    return code, buf.getvalue()


class Committed(unittest.TestCase):
    def test_committed_folder_matches_fresh_build(self):
        code, out = run("--check")
        self.assertEqual(code, 0, out)

    def test_committed_folder_passes_directory_rules(self):
        self.assertEqual(bdp.audit(COMMITTED), [])

    def test_version_follows_root_plugin(self):
        with open(
            os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8"
        ) as f:
            root = json.load(f)
        with open(
            os.path.join(COMMITTED, ".claude-plugin", "plugin.json"), encoding="utf-8"
        ) as f:
            built = json.load(f)
        self.assertEqual(built["version"], root["version"])
        self.assertEqual(built["license"], root["license"])
        self.assertEqual(built["skills"], "./skills/")

    def test_listing_names_its_maker(self):
        with open(
            os.path.join(COMMITTED, ".claude-plugin", "plugin.json"), encoding="utf-8"
        ) as f:
            built = json.load(f)
        self.assertIn("mjmirza", built["name"])
        self.assertIn(built["author"]["name"], built["displayName"])
        self.assertTrue(built["displayName"].startswith("Unofficial "))

    def test_readme_holds_no_install_command(self):
        # The directory flags install commands, which is why FAQ.md is left out of the build.
        with open(os.path.join(COMMITTED, "README.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("/plugin install", text)
        self.assertNotIn("plugin marketplace add", text)

    def test_skill_runs_no_bundled_program(self):
        with open(
            os.path.join(COMMITTED, "skills", "app-store-compliance", "SKILL.md"),
            encoding="utf-8",
        ) as f:
            text = f.read()
        self.assertNotRegex(text, r"(?m)\b(?:bash|python3|sh|node)\s+[\"$\w./]")
        self.assertNotRegex(text, r"scripts/|agent-os/")

    def test_skill_paths_exist_in_bundle(self):
        with open(
            os.path.join(COMMITTED, "skills", "app-store-compliance", "SKILL.md"),
            encoding="utf-8",
        ) as f:
            text = f.read()
        paths = re.findall(
            r"`((?:docs|data|references|templates)/[\w./-]+\.(?:md|json))`", text
        )
        self.assertTrue(paths)
        remote = set(bdp.remote_files())
        for p in paths:
            bundled = os.path.isfile(os.path.join(COMMITTED, p))
            self.assertTrue(bundled or p in remote, p)
            if not bundled:
                self.assertIn(bdp.RAW + p, text, p)

    def test_text_under_directory_limit(self):
        total = 0
        for base, _, names in os.walk(COMMITTED):
            for name in names:
                if os.path.splitext(name)[1].lower() not in bdp.IMAGE_EXT:
                    total += os.path.getsize(os.path.join(base, name))
        self.assertLessEqual(total, bdp.TEXT_LIMIT)

    def test_every_fetched_file_exists_in_repo(self):
        # Fetch URLs read main, so a listed file must exist in the repo to resolve once merged.
        remote = bdp.remote_files()
        self.assertTrue(remote)
        for p in remote:
            self.assertTrue(os.path.isfile(os.path.join(bdp.ROOT, p)), p)
        self.assertFalse(set(remote) & set(bdp.bundle_map()))

    def test_published_fetch_paths_still_exist(self):
        path = os.path.join(bdp.ROOT, bdp.PUBLISHED_FETCH_LIST)
        with open(path, encoding="utf-8") as f:
            published = [line.strip() for line in f if line.strip() and not line.startswith("#")]
        for p in published:
            self.assertTrue(os.path.isfile(os.path.join(bdp.ROOT, p)), p + " was published for fetch and must stay")
        # Append only. Every line already on main must still be in the list.
        rel = bdp.PUBLISHED_FETCH_LIST.replace(os.sep, "/")
        base = os.environ.get("GITHUB_BASE_REF") or "main"
        ref = None
        for cand in ("origin/" + base, base):
            ok = subprocess.run(["git", "-C", bdp.ROOT, "rev-parse", "--verify", "-q", cand + "^{commit}"],
                                capture_output=True)
            if ok.returncode == 0:
                ref = cand
                break
        if ref is None:
            # CI must compare against the base branch, never skip silently.
            self.assertFalse(os.environ.get("CI"), "base branch " + base + " not fetched, cannot check " + rel)
        else:
            got = subprocess.run(["git", "-C", bdp.ROOT, "show", ref + ":" + rel], capture_output=True, text=True)
            # A base without the list yet has nothing to compare against.
            if got.returncode == 0:
                on_main = [line.strip() for line in got.stdout.splitlines() if line.strip() and not line.startswith("#")]
                removed = sorted(set(on_main) - set(published))
                self.assertEqual(removed, [], "lines removed from " + rel)
        missing = sorted(set(bdp.remote_files()) - set(published))
        self.assertEqual(missing, [], "add these to " + bdp.PUBLISHED_FETCH_LIST)

    def test_core_files_exist(self):
        for p in bdp.CORE:
            self.assertTrue(os.path.isfile(os.path.join(bdp.ROOT, p)), p)

    def test_deadline_index_holds_every_open_deadline(self):
        with open(os.path.join(bdp.ROOT, "data", "regulatory-deadlines.json"), encoding="utf-8") as f:
            full = json.load(f)["deadlines"]
        with open(os.path.join(COMMITTED, bdp.DEADLINE_INDEX), encoding="utf-8") as f:
            index = json.load(f)
        with open(os.path.join(bdp.ROOT, "data", "regulatory-deadlines.json"), encoding="utf-8") as f:
            updated = json.load(f)["updated"]
        want = [r["id"] for r in full if not r.get("absorbed_into") or r.get("mandatory_date", "") > updated]
        self.assertEqual([r["id"] for r in index], want)
        for r in index:
            self.assertIn("source_url", r)

    def test_every_relative_link_resolves_inside_bundle(self):
        broken = []
        for base, _, names in os.walk(COMMITTED):
            for name in names:
                if not name.endswith(".md"):
                    continue
                path = os.path.join(base, name)
                with open(path, encoding="utf-8") as f:
                    for target in re.findall(r"\]\(([^)\s]+)", f.read()):
                        if re.match(r"^(?:[a-z][a-z0-9+.-]*:|#)", target, re.I):
                            continue
                        dest = os.path.normpath(
                            os.path.join(base, target.split("#")[0])
                        )
                        if not dest.startswith(COMMITTED) or not os.path.exists(dest):
                            broken.append(
                                f"{os.path.relpath(path, COMMITTED)} -> {target}"
                            )
        self.assertEqual(broken, [])


class Audit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.folder = os.path.join(self.tmp, "plugin")
        shutil.copytree(COMMITTED, self.folder)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def write(self, rel, data, mode="w"):
        path = os.path.join(self.folder, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, mode) as f:
            f.write(data)
        return path

    def test_clean_copy_passes(self):
        self.assertEqual(bdp.audit(self.folder), [])

    def test_over_text_limit_refused(self):
        self.write("docs/BIG.md", "x" * bdp.TEXT_LIMIT)
        self.assertTrue(any("KiB limit" in p for p in bdp.audit(self.folder)))

    def test_large_image_not_counted(self):
        self.write(".claude-plugin/big.png", b"\x89PNG" + b"0" * bdp.TEXT_LIMIT, "wb")
        self.assertFalse(any("KiB limit" in p for p in bdp.audit(self.folder)))

    def test_shell_script_refused(self):
        self.write("docs/run.sh", "echo hi\n")
        self.assertTrue(any("run.sh" in p for p in bdp.audit(self.folder)))

    def test_python_script_refused(self):
        self.write("tools.py", "print(1)\n")
        self.assertTrue(any("tools.py" in p for p in bdp.audit(self.folder)))

    def test_shebang_line_refused_even_in_markdown(self):
        self.write("docs/x.md", "#!/bin/sh\necho hi\n")
        self.assertTrue(any("#!" in p for p in bdp.audit(self.folder)))

    def test_agent_instruction_files_refused(self):
        for name in ("AGENTS.md", "claude.md"):
            self.write(name, "x\n")
        out = bdp.audit(self.folder)
        self.assertTrue(any(p.startswith("AGENTS.md") for p in out))
        self.assertTrue(any(p.startswith("claude.md") for p in out))

    def test_package_file_refused(self):
        self.write("package.json", "{}\n")
        self.assertTrue(
            any(p.startswith("package.json") for p in bdp.audit(self.folder))
        )

    def test_non_utf8_refused(self):
        self.write("docs/latin.md", b"caf\xe9\n", "wb")
        self.assertTrue(any("not UTF-8" in p for p in bdp.audit(self.folder)))

    def test_credential_read_refused(self):
        self.write("docs/k.md", "key = os.environ['APPLE_API_KEY']\n")
        self.assertTrue(any("credential" in p for p in bdp.audit(self.folder)))

    def test_placeholder_key_allowed(self):
        self.write("docs/k.md", "Set the header to YOUR_API_KEY.\n")
        self.assertEqual(bdp.audit(self.folder), [])

    def test_hooks_in_manifest_refused(self):
        path = os.path.join(self.folder, ".claude-plugin", "plugin.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        data["hooks"] = {"PreToolUse": []}
        data["mcpServers"] = {}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        out = bdp.audit(self.folder)
        self.assertIn(".claude-plugin/plugin.json: key hooks not allowed", out)
        self.assertIn(".claude-plugin/plugin.json: key mcpServers not allowed", out)

    def test_executable_file_refused(self):
        if os.name == "nt":
            self.skipTest("no exec bit on Windows")
        path = os.path.join(self.folder, "README.md")
        os.chmod(path, 0o755)
        self.assertTrue(any("executable" in p for p in bdp.audit(self.folder)))


class Drift(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.folder = os.path.join(self.tmp, "plugin")
        shutil.copytree(COMMITTED, self.folder)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_unchanged_copy_passes(self):
        self.assertEqual(run("--check", "--against", self.folder)[0], 0)

    def test_edited_file_fails(self):
        with open(
            os.path.join(self.folder, "docs", "APPLE.md"), "a", encoding="utf-8"
        ) as f:
            f.write("stale\n")
        code, out = run("--check", "--against", self.folder)
        self.assertEqual(code, 1)
        self.assertIn("docs/APPLE.md: content differs", out)

    def test_missing_file_fails(self):
        os.remove(os.path.join(self.folder, "data", "rejection-patterns.json"))
        code, out = run("--check", "--against", self.folder)
        self.assertEqual(code, 1)
        self.assertIn("data/rejection-patterns.json: missing", out)

    def test_extra_file_fails(self):
        with open(
            os.path.join(self.folder, "docs", "EXTRA.md"), "w", encoding="utf-8"
        ) as f:
            f.write("x\n")
        code, out = run("--check", "--against", self.folder)
        self.assertEqual(code, 1)
        self.assertIn("docs/EXTRA.md: not produced", out)

    def test_old_version_fails(self):
        path = os.path.join(self.folder, ".claude-plugin", "plugin.json")
        with open(path, encoding="utf-8") as f:
            data = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(re.sub(r'"version": "[^"]+"', '"version": "0.0.1"', data))
        code, out = run("--check", "--against", self.folder)
        self.assertEqual(code, 1)
        self.assertIn(".claude-plugin/plugin.json: content differs", out)

    def test_link_outside_bundle_goes_to_github(self):
        text = (
            "[guard](../agent-os/hooks/app-store-compliance-guard.sh) [apple](APPLE.md)"
        )
        out = bdp.rewrite_links(text, "docs/GOOGLE-PLAY.md", bdp.bundle_map())
        self.assertIn(bdp.BLOB + "agent-os/hooks/app-store-compliance-guard.sh", out)
        self.assertIn("(APPLE.md)", out)

    def test_skipped_doc_link_goes_to_github(self):
        out = bdp.rewrite_links("[faq](FAQ.md)", "docs/GOOGLE-PLAY.md", bdp.bundle_map())
        self.assertIn(bdp.BLOB + "docs/FAQ.md", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
