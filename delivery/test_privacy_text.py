import time
import unittest

import privacy_text

REFUSED = {
    "email": ["person@example.com", "person＠example.com", "person﹫example.com", "person%40example.com",
              "person%2540example.com", "taro (at) example (dot) jp", "taro [at] example.co.jp",
              "taro at example dot com", "taro アットマーク example.com", "a@b"],
    "url": ["HTTPS://example.com/x", "https://example.com", "www.example.com", "mailto:x", "tel:0312345678"],
    "phone": ["090-1234-5678", "０９０ー１２３４ー５６７８", "(03) 1234-5678", "03-1234-5678", "09012345678",
              "+81 90 1234 5678", "+1 (555) 123-4567", "555-123-4567"],
    "secret": ["password=hunter2", "pw=abc", "PW: abc", "パスワード：abc", "token: abc", "API_KEY=x",
               "-----BEGIN PRIVATE KEY-----", "op://vault/item", "ghp_" + "a" * 36],
}
ALLOWED = ["保存済みを確認", "No.1", "2026-12-13", "01-05-2026", "01.05.2026", "version 1.2.3", "build 202612130",
           "ビルド 42 を確認", "Data safety を確認した", "App access: sign-in not required", "icon@2x.png",
           "@AppStorage", "50%割引", "10:30 に確認", "bypass: none", "com.example.app", "dev.example.timer",
           "listing/ja-JP/description.txt", "StoreGate.app/Contents", "+2 items", "1702345678",
           "Checked at App Store Connect", "looked at page.html", "JPY 500", "pro_monthly subscription JPY 500 P1M"]


class PrivacyTextTest(unittest.TestCase):
    def test_disguised_addresses_phones_urls_and_secrets_are_found(self):
        for kind, samples in REFUSED.items():
            for sample in samples:
                with self.subTest(sample=sample):
                    self.assertIn(kind, privacy_text.kinds(sample))

    def test_dates_versions_build_numbers_and_ordinary_notes_are_not_flagged(self):
        for sample in ALLOWED:
            with self.subTest(sample=sample):
                self.assertEqual((), privacy_text.kinds(sample))

    def test_the_refusal_names_the_kind_and_never_the_value(self):
        sample = "person@example.com 090-1234-5678"
        found = privacy_text.kinds(sample)
        message = privacy_text.refusal(found, "メモ")
        self.assertEqual(("email", "phone"), found)
        self.assertIn("メールアドレス", message)
        self.assertIn("電話番号", message)
        for part in ("person", "example", "1234"):
            self.assertNotIn(part, message)

    def test_long_runs_take_linear_time(self):
        n = 200_000
        for text in ("a" * n, "a." * (n // 2), "0" * n, "a@" * (n // 2), "a at " * (n // 5), "www." * (n // 4),
                     "+1 " * (n // 3), "a@b." * (n // 4), "%40" * (n // 3)):
            started = time.monotonic()
            privacy_text.kinds(text)
            self.assertLess(time.monotonic() - started, 2.0, text[:8])


if __name__ == "__main__":
    unittest.main()
