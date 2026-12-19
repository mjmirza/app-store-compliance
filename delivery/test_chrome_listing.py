import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from chrome_listing import prepare


class ChromeListing(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        store = self.root / "store"
        (store / "screenshots/en").mkdir(parents=True)
        (store / "icon-128.png").touch()
        for locale in ("ja", "en"):
            messages = self.root / "extension/_locales" / locale
            messages.mkdir(parents=True)
            (messages / "messages.json").write_text('{"desc":{"message":"short"}}')
            (store / "screenshots" / ("en" if locale == "en" else "") / "1.png").touch()
            keys = ["名前", "短い説明", "詳しい説明"] if locale == "ja" else ["Name", "Short description", "Detailed description"]
            (store / f"listing.{locale}.md").write_text("\n".join(f"## {k}\n{v}" for k, v in zip(keys, ["App", "short", "long"])))
        (self.root / "extension/manifest.json").write_text(json.dumps(
            dict(name="App", version="1", default_locale="ja", description="__MSG_desc__", permissions=["activeTab"])))
        self.dashboard = store / "dashboard.md"
        self.dashboard.write_text("""カテゴリの候補: 写真
https://example.com/policy
## 単一の目的
日本語:
test
## 権限の理由
### activeTab
user click
## リモートコード
選択: No
理由:
local
## データの利用
- Website content
- Web history
チェックしない:
- Personally identifiable information
- Health information
- Financial and payment information
- Authentication information
- Personal communications
- Location
- User activity
チェックしない理由
- I do not A
- I do not B
- I do not C
""")

    def packet(self):
        with patch("chrome_listing.inspect_png", side_effect=[(128, 128), (640, 400), (1280, 800)]):
            return prepare(self.root, "public", "all", "free")

    def test_draft(self):
        result = self.packet()
        self.assertFalse(result["store_verified"])
        self.assertEqual(result["category_proposal"], "Art & Design")
        self.assertEqual(result["privacy"]["selected"], ["Website content", "Web history"])

    def test_missing_reason(self):
        self.dashboard.write_text(self.dashboard.read_text().replace("activeTab", "tabs"))
        with self.assertRaisesRegex(ValueError, "権限"):
            self.packet()

    def test_unknown_data(self):
        self.dashboard.write_text(self.dashboard.read_text().replace("Location", "Other"))
        with self.assertRaisesRegex(ValueError, "データ"):
            self.packet()

    def test_stale_summary(self):
        path = self.root / "store/listing.ja.md"
        path.write_text(path.read_text().replace("short", "stale"))
        with self.assertRaisesRegex(ValueError, "description"):
            self.packet()

    def test_missing_screenshot(self):
        (self.root / "store/screenshots/1.png").unlink()
        with self.assertRaisesRegex(ValueError, "スクリーン"):
            self.packet()
