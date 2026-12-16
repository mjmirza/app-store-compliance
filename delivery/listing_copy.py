"""Who writes the store listing text (name, short and full description, what's new), asked at `start`.

`start` keeps only the choice (a draft made from the app's own files, written by the person, or later), the languages
and an optional tone. No listing text is stored here. A draft is never treated as approved until the person has read it,
and typing it into a store or publishing it still needs the person's approval. The limits mirror
scripts/metadata-audit.py (a test keeps them equal); the rules mirror references/rules/metadata.md."""

CHOICES = (("draft", "下書きを作ってもらう（根拠はアプリのREADME・ソース・既存資料のみ。事実と違う機能や未検証の主張は書かない）"),
           ("self", "自分で書く"))
LANGUAGES = (("ja", "日本語のみ"), ("ja_en", "日本語と英語"))
TONES = (("polite", "丁寧"), ("friendly", "やわらかい"), ("concise", "簡潔"), ("none", "指定なし"))
CHOICE_KEYS = {key for key, _ in CHOICES} | {"later", "pending"}
LANGUAGE_KEYS = {key for key, _ in LANGUAGES} | {"pending"}
TONE_KEYS = {key for key, _ in TONES} | {"pending"}
HINT = ("ストア掲載文（アプリ名・短い説明・詳しい説明・新機能など）を誰が書くかを決めます。文章そのものはここに入力しません（保存もしません）。"
        "下書きを頼んだ場合も、あなたが読んで確認するまで承認済みにはならず、ストアへの入力・公開はあなたの承認のあとです。")

# Limits per store, equal to scripts/metadata-audit.py (FIELD_LIMITS, GOOGLE_FIELD_LIMITS).
LIMITS = {"google": {"name": 30, "short_description": 80, "description": 4000},
          "apple": {"name": 30, "subtitle": 30, "keywords": 100, "promotional_text": 170, "description": 4000}}
# The unit of each limit: characters unless named here. Apple states the keyword limit in bytes
# (scripts/metadata-audit.py BYTE_LIMITED); counting them as UTF-8 is Launch Tower's reading, as the page names no encoding.
UNITS = {"apple": {"keywords": "bytes"}}
# Where the limits were read, and the day.
LIMIT_SOURCES = {
    "apple": ({"fields": ("keywords", "promotional_text", "description"), "verified_on": "2026-12-13",
               "source_url": "https://developer.apple.com/help/app-store-connect/reference/app-information/"
                             "platform-version-information"},
              {"fields": ("name", "subtitle"), "verified_on": "2026-12-13",
               "source_url": "https://developer.apple.com/help/app-store-connect/reference/app-information/"
                             "app-and-compliance-information"}),
    "google": ({"fields": ("name", "short_description", "description"), "verified_on": "2026-10-15",
                "source_url": "https://support.google.com/googleplay/android-developer/answer/9859152"},),
}


def unit(store, field):
    """'bytes' or 'chars' for one store field."""
    return UNITS.get(store, {}).get(field, "chars")


def limit_label(store, field):
    """The limit as a person reads it, for example 100バイト or 30文字."""
    return f"{LIMITS[store][field]}{'バイト' if unit(store, field) == 'bytes' else '文字'}"

RULES = ("価格・割引・順位（No.1、最高、人気など）を書かない",
         "他のストアや他のアプリ・他社サービスに触れない",
         "まだ実装していない機能や、将来の予定を約束しない",
         "絵文字・全大文字・過度な記号の装飾を入れない",
         "根拠はアプリのREADME・ソース・既存資料だけにして、確認できない機能や効果を書かない",
         "他のストアの語（例 Google Playの文面にApp Store）を入れない")
AFTER_DRAFT = ("下書きを保存したら `python3 scripts/metadata-audit.py <メタデータのフォルダ> --platform google`（Appleは既定）を通し、"
               "指摘が残るあいだは直してから、あなたが読んで確認します。")


DRAFT_AUDITED = ("掲載文の下書きは掲載原稿の監査に合格しています。あなたの確認は、審査送信の確認票（approval-packet）で"
                 "掲載文の全文を見て承認するときに行います。それまでは承認済みの掲載文として扱いません。")


def decision(values):
    choice = values.get("listing_copy")
    return {"choice": "pending" if choice in (None, "", "pending") else choice,
            "languages": values.get("listing_languages", "ja") if values.get("listing_languages") not in (None, "", "pending") else "ja",
            "tone": values.get("listing_tone") if values.get("listing_tone") not in (None, "", "pending") else "none"}


def limits_for(values):
    chosen = [part for part in (values.get("platforms") or "").split(",") if part]
    result = {}
    if not chosen or "android" in chosen:
        result["google"] = LIMITS["google"]
    if not chosen or {"ios", "macos"} & set(chosen):
        result["apple"] = LIMITS["apple"]
    return result


def summary(values):
    chosen = decision(values)
    return {"choice": chosen["choice"], "languages": chosen["languages"] if chosen["choice"] == "draft" else None,
            "tone": chosen["tone"] if chosen["choice"] == "draft" else None,
            "rules": list(RULES) if chosen["choice"] == "draft" else [],
            "limits": limits_for(values) if chosen["choice"] == "draft" else {},
            "limit_units": {store: dict(UNITS[store]) for store in limits_for(values) if store in UNITS}
            if chosen["choice"] == "draft" else {},
            "approved": False,
            "after_draft": AFTER_DRAFT if chosen["choice"] == "draft" else None}


def notes(values):
    chosen = decision(values)
    if chosen["choice"] == "pending":
        return ["掲載文の書き手が未定です。" + HINT + "未定のままだと、ストアの掲載を入力する前（遅くとも審査提出の前）に止まります。"]
    if chosen["choice"] == "later":
        return ["掲載文の書き手は後で決めます。掲載を入力する前までに、下書きを作るか自分で書くかを決めてください。"]
    if chosen["choice"] == "self":
        return ["掲載文は自分で書きます。書いたあとに `python3 scripts/metadata-audit.py <メタデータのフォルダ>` で文字数と表現を確認できます。"]
    text = ("掲載文の下書きを作ります（" + dict(LANGUAGES)[chosen["languages"]] + "）。守る条件: " + "。".join(RULES) + "。"
            + AFTER_DRAFT + "下書きは、あなたが確認するまで承認済みにしません。")
    return [text]


def check_message(values, audited=False):
    """The resume message for the listing text, or None when the person writes it. Undecided is a stop. A draft waits
    until the listing audit passes; after that the person's reading is the submission approval, whose packet shows the
    whole text, so the check does not stop the release a second time with nothing that could ever clear it."""
    chosen = decision(values)["choice"]
    if chosen in ("pending", "later"):
        return "blocked", "掲載文の書き手が未定です（下書きを作るか、自分で書くか）。ストアに掲載を入力する前に決めてください。"
    if chosen == "draft" and audited:
        return "pass", DRAFT_AUDITED
    if chosen == "draft":
        return "pending", ("掲載文は下書きを作る方針です。下書きはあなたが確認するまで承認済みにしません。条件: " + "。".join(RULES) + "。"
                           + AFTER_DRAFT + "ストアへの入力・公開は、あなたの承認のあとです。")
    return None
