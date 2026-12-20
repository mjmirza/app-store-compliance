"""First-run guide: the questions asked before an app is registered, kept as a resumable draft.

The draft holds only choices and local names. URLs, contact addresses and credentials are never asked for or kept here.
The one exception to asking is the testers: the plan (A or B), a head count and whether the list is ready are kept, but the
tester addresses themselves are not. They are checked by `tester-check` from stdin (counts only) and typed into the store
screen when that step runs."""
import json
import os
from pathlib import Path
import re
import subprocess

from idrules import bundle_problem, id_rules
from intake import APP_DECLARATIONS, CODE_LISTS, DATA_TYPE_LABELS, PENDING, code_list, declaration_questions, question
from leadtimes import lead_times
import contacts
import play_account
import listing_copy
import regions
import pages
import products
import repo_hints
import store_locales
import testers
from preflight import tool_checks
from suggest import suggestions
import dependencies
import privacy_text

DRAFT_ID = "start:draft"
PLATFORMS = ("ios", "android", "macos")
# ストア選択に「準備中」として種類ごとに並べるだけのストアと端末。まだ選べず、規則・手続き・登録用ファイルは何も持たない。
COMING_SOON = (
    ("拡張機能", (("chrome_web_store", "Chrome ウェブストア"), ("edge_addons", "Microsoft Edge アドオン"),
                 ("firefox_addons", "Firefox アドオン"), ("safari_extension", "Safari 拡張（App Store）"))),
    ("パソコン", (("microsoft_store", "Microsoft Store"), ("steam", "Steam"))),
    ("Android・iPhone の別のストア", (("galaxy_store", "Samsung Galaxy Store"), ("amazon_appstore", "Amazon Appstore"),
                                    ("huawei_appgallery", "Huawei AppGallery"), ("china_android", "中国の Android ストア"),
                                    ("rustore", "RuStore"), ("japan_alternative", "日本の代替アプリストア"))),
    ("App Store・Google Play の別の端末", (("watchos", "Apple Watch"), ("tvos", "Apple TV"), ("visionos", "Apple Vision Pro"),
                                        ("wear_os", "Wear OS"), ("google_tv", "Google TV"), ("chromebook", "Chromebook"))),
)
WAITING = {code: label for _, stores in COMING_SOON for code, label in stores}
PLATFORM_CHOICE = "対象ストアは ios, android, macos から選んでください。"
YES_NO = (("yes", "はい"), ("no", "いいえ"))
METHODS = (("flutter", "Flutter"), ("xcode", "Xcode（ネイティブiOS/macOS）"), ("gradle", "Gradle（ネイティブAndroid）"),
           ("ci", "CIが署名済み成果物を作る"))
IRREVERSIBLE = ("Bundle ID / パッケージ名は、ストアにアプリを作った後は変更できない前提で決めてください。"
                "Google Playのパッケージ名は公式に永続・再利用不可です。AppleのBundle IDは、ビルドをアップロードした後は変更できません（公式）。")
SAME = "same"
CATEGORY = re.compile(r"[A-Z][A-Z0-9_]{1,63}\Z")
SKU = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")
LOCALE = re.compile(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,4})?\Z")
# The two languages offered as the default language. Each store's code for them, and for every other listing
# language, comes from data/store-locales.json.
DEFAULT_LANGUAGES = ("ja", "en-US")
APPLE_INFO = "https://developer.apple.com/help/app-store-connect/reference/app-information/app-information"
PLAY_LANGUAGES = "https://support.google.com/googleplay/android-developer/answer/9844778"
FREE_PAID = ("Google Playは、一度でも無料で提供したアプリを有料に変更できません（有料から無料へは変更できます）。"
             "有料にする可能性があるなら、最初に「有料」を選んでください。")
PLAY_PRICES = "https://support.google.com/googleplay/android-developer/answer/6334373"
ANDROID = ("android",)
APPLE = ("ios", "macos")
TESTER_PLANS = (("self", "A. 自分のアカウントだけ"),
                ("others", "B. 知人・協力者も加える（クローズドテスト用に12人以上を集める場合を含む）"))
TESTER_EMAILS = (("ready", "準備できている（アドレスはストア画面に入力する時に渡す）"), ("later", "後で集める"))
TESTER_HINT = ("テスターのメールアドレスはここに入力しません（保存もしません）。人数の方針と、準備できているかだけを記録します。"
               "アドレスは、ストア画面（Play Consoleのテスター メーリング リストなど）に入力する時に、あなたから受け取ります。")
TESTER_COUNT = re.compile(r"[0-9]{1,3}\Z")
LANGUAGES = (("ja", "日本語"), ("en-US", "英語（米国）"), ("other", "その他（ストアの一覧から選ぶ）"))


def only(item, platforms):
    """Mark a question as asked only when one of these platforms is chosen."""
    return {**item, "only": list(platforms)}


DECLARE = declaration_questions()
DECLARE_HINT = ("ストアの申告（App Privacy・Data safety・年齢・広告・審査用ログインなど）に使います。"
                "ここで答えると、版ごとの確認リストに最初から入ります。")

REPO_HINT = ("最初に、この端末にあるアプリのソースのフォルダを選びます（絶対パス）。中のファイルを読み取るだけで、"
             "推奨値を出します。何も書き換えず、ネットワークにも出ません。")

ROUNDS = (
    ("repo", "アプリのフォルダ", (question("repo", "アプリのフォルダ", REPO_HINT, group="start"),)),
    ("platforms", "対象とアプリ", (
        {**question("platforms", "対象ストア（複数可）", "ios, android, macos をカンマ区切りで。"
                    "ほかのストアと端末（Chrome ウェブストア、Steam など）は準備中で、まだ選べません", group="start"),
         "coming_soon": [{"value": code, "label": label, "group": group} for group, stores in COMING_SOON for code, label in stores]},
        question("app_source", "使うアプリ", "既存のアプリか、テスト用の新規か",
                 (("existing", "既存のアプリ"), ("new", "テスト用に新規"))),
        question("name", "アプリ名", "ストアに出す名前です。日本語でも構いません（2〜30文字。連絡先やURLは入力しない）。例　Simple Timer", group="start"))),
    ("ids", "手続きのIDルールとID", (
        question("bundle", "Bundle ID / パッケージ名", "手続きで入力するID。下のルールを読んでから決めます。例　com.example.timer", group="start"),
        {**question("package_name", "Androidのパッケージ名",
                    "Bundle IDと同じにするなら same と答えます。ストアごとに分けるなら、ここにAndroid用のIDを書きます"
                    "（Androidではハイフンが使えません）。上の欄はApple用のBundle IDになります", group="start"),
         "both_stores": True, "default": SAME})),
    ("basics", "ストアにアプリを作るときの基本値", (
        question("default_language", "既定の言語", "ストアでアプリを作るときに選ぶ言語です。App Store Connectではいつでも変更できます（公式）。"
                 "Google Playで変更できるかは未確認のため、変更できない前提で選びます", LANGUAGES),
        question("locales", "掲載する言語（複数可）", "掲載文と画像を用意する言語を、カンマ区切りで書きます。日本語は ja、英語（米国）は en-US。"
                 "例　ja,en-US。既定の言語は先頭に入ります。Google Playでは ja を ja-JP として登録します。"
                 "それ以外の言語は、各ストアのコードをそのまま書きます", group="start"),
        only(question("sku", "SKU（App Store Connect）", "App Store Connectでアプリを作るときに入力する管理用のIDです。利用者には見えません。"
                      "追加後は変更できません（公式）。英数字・ハイフン・ピリオド・アンダースコアが使え、先頭は英数字にします。"
                      "迷ったらBundle IDと同じにします", group="start"), APPLE),
        only(question("app_type", "アプリかゲームか", "Play Consoleでアプリを作るときに選びます。後から変更できます（公式）",
                      (("app", "アプリ"), ("game", "ゲーム"))), ANDROID),
        question("price_type", "無料か有料か", "有料や課金があると、本人が行う契約などが増えます。" + FREE_PAID,
                 (("free", "無料"), ("paid", "有料"))),
        question("purchases", "アプリ内課金・サブスクリプション", "アプリ内で支払いがあるかを選びます。あれば、本人が行う手続きが増えます", YES_NO))),
    ("money", "価格と課金商品", (
        {**question("base_territory", "価格の基準の国",
                    "App Store Connectの3文字の地域ID。日本は JPN、米国は USA。他の国の価格はストアがこの価格から決めます", group="start"),
         "when": {"key": "price_type", "is": "paid"}},
        {**question("base_price", "基準の価格", "基準の国の通貨で、JPY 500 の形で書きます", group="start"),
         "when": {"key": "price_type", "is": "paid"}},
        {**question("products", "課金商品の一覧", products.HINT, group="start"), "when": {"key": "purchases", "is": "yes"}})),
    ("regions", "配信する国・地域", (
        {**question("distribution", "配信する国・地域", regions.HINT, regions.CHOICES, group="start"), "default": regions.DEFAULT},
        {**question("distribution_countries", "配信する国", "2文字の地域コードをカンマ区切りで。例　JP,US", group="start"),
         "when": {"key": "distribution", "is": "specific"}})),
    ("identity", "確認表の確定と題材", (
        question("bundle_confirm", "下の確認表の値で確定しますか",
                 "アプリ名・パッケージ名・既定の言語・アプリ/ゲーム・無料/有料の表を見て、はいを選びます。" + IRREVERSIBLE, YES_NO),
        question("framework", "題材・フレームワーク", "ビルド方式を選びます", METHODS))),
    ("pages", "プライバシーポリシーとサポートページの置き場所", (
        question("pages_place", "ポリシーとサポートページの置き場所",
                 "Play ConsoleとApp Store Connectの掲載情報、Data safety・App Privacy、アプリ内のリンクに必要です。"
                 "URLとメールはここでは入力しません。選ばずに進めると、既定のGitHub Pagesになります。" + pages.WHEN, pages.PLACES, group="start"),
        {**question("pages_connect", "GitHubとのつなぎ方", pages.CONNECT_HINT, pages.CONNECT, group="start"),
         "when": {"key": "pages_place", "is": "github_pages"}},
        {**question("pages_status", "もう公開していますか", "公開済みなら、その状態で進めます。URLが開くかは `pages-check` で確認できます",
                    pages.STATUS), "when": {"key": "pages_place", "not": "later"}})),
    ("contacts", "ストアの連絡先メール", (
        question("contact_public", "ストアに表示される連絡先のアドレス", contacts.PUBLIC_HINT + contacts.HINT, contacts.POLICIES, group="start"),
        {**question("contact_private", "審査機関・ストアにだけ渡る連絡先のアドレス", contacts.PRIVATE_HINT + contacts.HINT,
                    contacts.PRIVATE_POLICIES, group="start"), "when": {"key": "contact_public", "in": ["app", "shared", "personal"]}},
        {**question("contact_ready", "そのアドレスは作成済みですか", "受信できる状態かだけを答えます。" + contacts.WHEN_CREATE, contacts.READY),
         "when": {"key": "contact_public", "in": ["app", "shared", "personal"]}})),
    ("listing", "ストア掲載文の書き手", (
        question("listing_copy", "ストア掲載文の下書き", listing_copy.HINT, listing_copy.CHOICES + (("later", "後で決める"),), group="start"),
        {**question("listing_languages", "掲載文の言語", "下書きを頼む場合の言語です", listing_copy.LANGUAGES, group="start"),
         "when": {"key": "listing_copy", "is": "draft"}},
        {**question("listing_tone", "文体の希望（任意）", "決まっていなければ「指定なし」で構いません。文体は、事実と違う内容を書く理由にはなりません",
                    listing_copy.TONES, group="start"), "when": {"key": "listing_copy", "is": "draft"}})),
    ("testers", "テストに入れる人", (
        question("tester_plan", "テストの人数方針", "内部テストなどに入れる人の範囲です。" + TESTER_HINT, TESTER_PLANS, group="start"),
        {**question("tester_count", "テスターの人数（自分を含む）", "目安の人数を数字で。クローズドテストの最低人数は下の待機表示を参照",
                    group="start"), "when": {"key": "tester_plan", "not": "self"}},
        {**question("tester_emails", "テスターのメールアドレスの準備", TESTER_HINT, TESTER_EMAILS),
         "when": {"key": "tester_plan", "not": PENDING}})),
    ("release", "最初の版", (
        question("version", "最初の版", "例　1.0.0", group="start"),
        question("build", "ビルド番号", "例　1", group="start"))),
    ("accounts", "アカウントと端末", (
        only(question("apple_account", "Apple Developer Program", "加入済みか",
                      (("have", "加入済み"), ("none", "未加入"), ("na", "iOS/macOSは対象外"))), APPLE),
        only(question("play_account", "Google Playの開発者アカウント", "個人か組織かで製品版までの待ち時間が変わる可能性があります。金融・医療（ヘルスアプリ）・VPN・行政の申告は、組織アカウントでなければ否認されます",
                      (("personal", "個人"), ("organization", "組織"), ("none", "未作成"), ("na", "Androidは対象外"))), ANDROID),
        only(question("mac", "Macと Xcode", "iOS/macOSのビルドと署名に必要です",
                      (("yes", "使える"), ("no", "使えない"), ("na", "対象外"))), APPLE))),
    ("declare_data", "申告：データ・広告・対象年齢", (DECLARE["data"], DECLARE["ads"], DECLARE["age"])),
    ("declare_detail", "申告：データの種類と分野", ({**DECLARE["data_types"], "when": {"key": "data", "is": "transmitted"}},
                                                  {**DECLARE["tracking"], "when": {"key": "data", "is": "transmitted"}}, DECLARE["regulated"])),
    ("declare_content", "申告：内容", (DECLARE["sensitive_content"], DECLARE["ugc"], DECLARE["ai"])),
    ("declare_access", "申告：アカウントと審査", (DECLARE["account_creation"], DECLARE["app_access"], DECLARE["rights"])),
    ("declare_export", "申告：暗号化", (only(DECLARE["encryption"], APPLE),)),
    ("apple_listing", "App Storeのカテゴリと著作権表示", (
        only(question("apple_category", "App Storeのカテゴリ", "App Store Connect APIのカテゴリIDを、主・副の順にカンマ区切りで2つまで書きます"
                      "（大文字の英字とアンダースコア。例　PRODUCTIVITY）。反映するときにAppleが返す一覧と比べ、一覧にないIDは送りません",
                      group="start"), APPLE),
        only(question("copyright_holder", "著作権表示の権利者名", "App Storeに表示されます。年は反映するときに自動で付けます（例　2026 Example Inc. の"
                      "「Example Inc.」の部分）。連絡先やURLは入力しない", group="start"), APPLE))),
)
FIELDS = {item["key"]: item for _, _, items in ROUNDS for item in items}


def _locale_choices():
    """Every listing language either store lists, in the form `start` keeps it, with the store's English name."""
    try:
        data = json.loads(store_locales.DATA.read_text(encoding="utf-8"))
        table = store_locales.table()
    except (OSError, ValueError):
        return []
    if table is None:
        return []
    seen, found = set(), []
    for store in ("apple", "google"):
        for item in data["stores"][store]["locales"]:
            code = store_locales.canonical(item["code"], table)
            if code and code not in seen:
                seen.add(code)
                found.append({"value": code, "label": item["name"]})
    return found


# Lists the Mac app shows as boxes to tick, so nobody types a code. The answer is still the same comma-separated codes
# the CLI takes; `choice_hint` replaces the typing instructions on the screen. A "none" choice cannot be combined.
MULTI_CHOICES = {
    "data_types": ([{"value": code, "label": label} for code, label in DATA_TYPE_LABELS.items()],
                   "SDKが送る分も含め、当てはまるものすべてに印を付けます。"),
    "regulated": ([{"value": code, "label": label} for code, label in CODE_LISTS["regulated"].items()],
                  "当てはまるものすべてに印を付けます。どれにも当てはまらなければ「どれもない」だけに印を付けます。"),
    "locales": (_locale_choices(), "掲載文と画像を用意する言語に印を付けます。既定の言語は、印がなくても先頭に入ります。"
                "選んだストアが扱わない言語は、保存するときに知らせます。"),
}
for _key, (_choices, _hint) in MULTI_CHOICES.items():
    FIELDS[_key].update(choices=_choices, multi=True, choice_hint=_hint, exclusive=["none"] if _key == "regulated" else [])
# Filled in by the Mac app from the system's region list (ISO 3166 two-letter codes with their Japanese names).
FIELDS["distribution_countries"].update(choices_from="regions", multi=True,
                                        choice_hint="配信する国に印を付けます。上の欄で名前を探せます。")
# The products are entered one row at a time on the screen; the app writes the same "ID 種類 通貨 金額 [期間]" text.
FIELDS["products"].update(builder={
    "types": [{"value": code, "label": label} for code, label in products.TYPES.items()],
    "periods": [{"value": code, "label": label + ("" if apple else "（Google Playだけ）")}
                for code, (label, apple) in products.PERIODS.items()],
    "repeating": ["subscription"]},
    choice_hint="商品を1行ずつ足します。IDは保存した後に変えられず、使い回しもできません。")
REQUIRED = ("platforms", "name", "framework", "repo", "bundle", "bundle_confirm", "version", "build")
REQUIRED_ANDROID = ("app_type", "price_type")
REQUIRED_ANY = ("default_language",)


def applies(item, values):
    """Whether this question is asked: it has no platform limit, no store is chosen yet, or a chosen store matches."""
    limit = item.get("only")
    chosen = platforms_of(values)
    if item.get("both_stores") and not ("android" in chosen and set(APPLE) & set(chosen)):
        return False
    when = item.get("when")
    if when and "in" in when:
        if values.get(when["key"]) not in when["in"]:
            return False
    elif when and "is" in when:
        if values.get(when["key"]) != when["is"]:
            return False
    elif when and values.get(when["key"], PENDING) in (when["not"], PENDING):
        return False
    return not limit or not chosen or bool(set(limit) & set(chosen))


def required(values):
    return REQUIRED + REQUIRED_ANY + (REQUIRED_ANDROID if "android" in platforms_of(values) else ())


def slug(name):
    value = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return value if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", value) else ""


INTERNAL_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z")


def id_from(name, bundle):
    """The internal ID taken from the name when the name has a Latin letter, otherwise from the last part of the Bundle
    ID. Digits alone are not enough: "よるの1まい" would become "1", which says nothing about the app and is easily
    taken for a number in a release ID such as 1/android/0.1.10/11/closed."""
    named = slug(name or "")
    return named if re.search(r"[a-z]", named) else slug((bundle or "").split(".")[-1])


def app_id(values):
    """The internal ID Launch Tower files the app under. It never reaches a store. It is the one chosen with `start --id`,
    or comes from the name when the name has a Latin letter, otherwise from the last part of the Bundle ID, so a
    name written only in Japanese is accepted."""
    if values.get("app_id"):
        return values["app_id"]
    name, bundle = values.get("name", PENDING), values.get("bundle", PENDING)
    return id_from(name if name != PENDING else "", bundle if bundle != PENDING else "")


def split_ids(values):
    """Whether Android has a package name of its own, apart from the Bundle ID."""
    return "android" in platforms_of(values) and values.get("package_name", PENDING) not in (PENDING, SAME)


def store_bundle(values, platform):
    return values["package_name"] if platform == "android" and split_ids(values) else values["bundle"]


def bundle_platforms(values):
    """The stores the shared ID field has to satisfy: all chosen ones, or only Apple's once Android has its own."""
    chosen = platforms_of(values)
    return [p for p in chosen if p != "android"] if split_ids(values) and set(APPLE) & set(chosen) else chosen


def locales_of(values, platform):
    """The listing languages for one store, in that store's codes, the default language first."""
    answer = values.get("locales", PENDING)
    chosen = [] if answer == PENDING else answer.split(",")
    default = values.get("default_language", PENDING)
    if default in DEFAULT_LANGUAGES:
        chosen = [default, *[code for code in chosen if code != default]]
    data = store_locales.table()
    if data is None:
        return chosen or list(DEFAULT_LOCALES[:1])
    return [store_locales.code_for(code, family(platform), data) or code for code in chosen or DEFAULT_LOCALES[:1]]


def listing_locales(chosen, values):
    """The typed listing languages in the form they are kept in, refusing one a chosen store does not list."""
    data = store_locales.table()
    if data is None:
        raise ValueError("言語の一覧（data/store-locales.json）を読み込めません。Launch Towerのファイルが揃っているか確認してください。")
    kept = []
    for code in chosen:
        found = store_locales.canonical(code, data)
        if found is None:
            raise ValueError(f"{code} は、App StoreとGoogle Playのどちらの掲載言語の一覧にもありません。"
                             "コードの綴りを確認してください（例　ja、en-US、fr-FR）。")
        for platform in dict.fromkeys(family(p) for p in platforms_of(values)):
            if store_locales.code_for(found, platform, data) is None:
                store = store_locales.STORES[store_locales.store_of(platform)]
                raise ValueError(f"{code} は、{store}の掲載言語の一覧にありません（同じ言語として扱うコードもありません）。"
                                 f"{store}に出す場合は、一覧にある言語を選んでください。")
        kept.append(found)
    return list(dict.fromkeys(kept))


def clean(key, value, values=None):
    values = values or {}
    if isinstance(value, list) and key == "platforms":
        value = ",".join(str(item) for item in value)
    if not isinstance(value, str) or len(value) > (2000 if key == "products" else 300) or any(not c.isprintable() for c in value):
        raise ValueError("回答の形式を確認してください。")
    value = value.strip()
    # The app folder is a path the person picked, not an answer about a person; every other answer is refused
    # when it looks like an address, a phone number, a URL or a secret, and the message never repeats it.
    found = () if key == "repo" else privacy_text.kinds(value)
    if found:
        if key.startswith("contact_") and "email" in found:
            raise ValueError(contacts.ADDRESS_ERROR)
        raise ValueError(privacy_text.refusal(found, FIELDS[key]["title"]))
    if value in ("", PENDING):
        return PENDING
    options = {option["value"] for option in FIELDS[key]["options"]}
    if options:
        if value not in options:
            raise ValueError(f"{FIELDS[key]['title']}の選択肢を確認してください。")
    elif key in CODE_LISTS:
        value = code_list(key, value)
    elif key == "platforms":
        chosen = sorted({part for part in re.split(r"[\s,、]+", value.lower()) if part})
        waiting = [label for code, label in WAITING.items() if code in chosen]
        if waiting:
            hint = " ローカル試運転は chrome-trial を使えます。" if "chrome_web_store" in chosen else ""
            raise ValueError(f"{'・'.join(waiting)}は準備中のため、まだ選べません。{PLATFORM_CHOICE}{hint}")
        if not chosen or set(chosen) - set(PLATFORMS):
            raise ValueError(PLATFORM_CHOICE)
        value = ",".join(chosen)
    elif key == "name":
        least = 2 if set(APPLE) & set(platforms_of(values)) else 1
        if "/" in value or not least <= len(value) <= 30:
            raise ValueError("アプリ名は30文字以内（App Storeは2文字以上）で、連絡先やURLを入れないでください。")
    elif key == "bundle":
        problem = bundle_problem(value, bundle_platforms(values))
        if problem or len(value) > 155:
            if problem and len(bundle_platforms(values)) > 1 and "android" in platforms_of(values):
                problem += " ストアごとに分けるなら、この欄をApple用にして、package_name にAndroid用のIDを答えます。"
            raise ValueError(problem or "Bundle ID / パッケージ名は155字以内にしてください。")
    elif key == "package_name":
        if value.lower() == SAME:
            return SAME
        problem = bundle_problem(value, ["android"])
        if problem or len(value) > 155:
            raise ValueError(problem or "パッケージ名は155字以内にしてください。")
    elif key == "apple_category":
        chosen = [part.upper() for part in re.split(r"[\s,、]+", value) if part]
        if not 1 <= len(chosen) <= 2 or len(set(chosen)) != len(chosen) or any(not CATEGORY.match(part) for part in chosen):
            raise ValueError("カテゴリは PRODUCTIVITY のようなIDを、主・副の順に2つまで、カンマ区切りで入力してください。")
        value = ",".join(chosen)
    elif key == "copyright_holder":
        if len(value) > 100:
            raise ValueError("権利者名は100文字以内で、連絡先やURLを入れないでください。")
    elif key == "distribution_countries":
        value = regions.parse_countries(value)
    elif key == "base_territory":
        value = value.upper()
        if not re.fullmatch(r"[A-Z]{3}", value):
            raise ValueError("基準の国は JPN のような3文字の地域IDで入力してください。")
    elif key == "base_price":
        value = products.price(value)
    elif key == "products":
        value = products.encode(products.parse(value, platforms_of(values)))
    elif key == "sku":
        if not SKU.match(value):
            raise ValueError("SKUは英数字で始め、英数字・ハイフン・ピリオド・アンダースコアだけにしてください（100字以内）。")
    elif key == "locales":
        chosen = list(dict.fromkeys(part for part in re.split(r"[\s,、]+", value) if part))
        if not chosen or len(chosen) > 20 or any(not LOCALE.match(code) for code in chosen):
            raise ValueError("掲載する言語は ja,en-US のように、言語コードをカンマ区切りで入力してください。")
        value = ",".join(listing_locales(chosen, values))
    elif key == "version":
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", value):
            raise ValueError("版は 1.0.0 のような数字とドットで入力してください。")
    elif key == "build":
        if not re.fullmatch(r"[0-9]{1,9}", value):
            raise ValueError("ビルド番号は数字で入力してください。")
    elif key == "tester_count":
        if not TESTER_COUNT.match(value) or not int(value):
            raise ValueError("テスターの人数は1から999の数字で入力してください（メールアドレスは入力しないでください）。")
    elif key == "repo":
        path = Path(value).expanduser()
        if not path.is_absolute() or not path.is_dir():
            raise ValueError("アプリのフォルダは、存在する絶対パスで指定してください。")
        value = str(path.resolve())
    return value


def answer_order(name):
    """The stores first, then the Android ID: the other answers are checked against them."""
    return ("platforms", "package_name").index(name) if name in ("platforms", "package_name") else 2


def update(draft, answers):
    if not isinstance(answers, dict) or not answers or answers.keys() - FIELDS.keys():
        raise ValueError("表示された質問の項目だけを回答してください。")
    values = dict(draft.get("answers", {}))
    kept = {k: v for k, v in draft.items() if k not in ("written", "registered")}
    if "repo" in answers:
        repo = clean("repo", answers["repo"], values)
        if repo != values.get("repo"):
            # 別のフォルダから採用した推奨値は持ち越さない。
            for key in kept.pop("adopted", []):
                values.pop(key, None)
            kept.pop("reviewed", None)
    for key in sorted(answers, key=answer_order):
        values[key] = clean(key, answers[key], values)
    return {**kept, "id": DRAFT_ID, "answers": values}


def choose_id(draft, value):
    """Set the internal ID by hand, when the one taken from the name is already another app's."""
    if not isinstance(value, str) or not INTERNAL_ID.match(value):
        raise ValueError("内部IDは英小文字・数字・ハイフンで、先頭を英小文字か数字にして64文字以内で指定してください。")
    kept = {k: v for k, v in draft.items() if k not in ("written", "registered")}
    return {**kept, "id": DRAFT_ID, "answers": {**draft.get("answers", {}), "app_id": value}}


def accepted_language(code, values):
    """One language of the app may be unknown to a chosen store; the others are still recommended."""
    try:
        clean("locales", code, values)
    except ValueError:
        return False
    return True


def proposal(draft):
    """The recommended answers still open for this draft: what the app folder shows, then Launch Tower's own defaults.
    Each value passed the same check as a typed answer, so one a chosen store refuses is left out."""
    values = dict(draft.get("answers", {}))
    repo = values.get("repo")
    if repo in (None, PENDING):
        return []
    found = repo_hints.find(repo)
    for key, value in (("distribution", regions.DEFAULT), ("pages_place", recommended_pages(FIELDS["pages_place"], values)["default"])):
        if key in found:
            continue
        found[key] = {"value": value, "evidence": ["Launch Towerの既定"], "partial": False}
    rows = []
    for key in sorted(found, key=answer_order):
        if values.get(key, PENDING) != PENDING:
            continue
        candidate = found[key]["value"]
        try:
            if key == "locales":
                candidate = ",".join(code for code in candidate.split(",") if accepted_language(code, values))
            value = clean(key, candidate, values)
        except ValueError:
            continue
        if value == PENDING or found[key]["partial"] or not applies(FIELDS[key], values):
            continue
        values[key] = value
        rows.append({**FIELDS[key], "value": value, "label": label_of(key, value), "evidence": found[key]["evidence"][:3]})
    order = list(FIELDS)
    return sorted(rows, key=lambda row: order.index(row["key"]))


def adopt(draft, answers=None):
    """Save the recommended answers the person accepted, with their own changes on top."""
    if draft.get("answers", {}).get("repo") in (None, PENDING):
        raise ValueError("先にアプリのフォルダを選んでください。")
    given = dict(answers or {})
    if "repo" in given:
        raise ValueError("アプリのフォルダは、推奨値の採用とは別に答えてください。")
    accepted = {row["key"]: row["value"] for row in proposal(draft)}
    merged = {**accepted, **given}
    result = update(draft, merged) if merged else dict(draft)
    result["reviewed"] = result["answers"]["repo"]
    result["adopted"] = sorted(set(draft.get("adopted", [])) | set(accepted))
    return result


# 質問ごとに、画面で欄の下に出すIDルール（data/store-id-rules.json の field）。
RULE_FIELDS = {"bundle": ("bundle_id", "package_name"), "package_name": ("package_name",), "sku": ("sku",),
               "name": ("store_name",), "default_language": ("default_language",), "price_type": ("price_type",),
               "app_type": ("app_type",)}


def with_rules(item, rules):
    """The question with the rules of the chosen stores for its field, and whether any makes the answer permanent."""
    fields = RULE_FIELDS.get(item["key"])
    if not fields:
        return item
    shown = [{key: row[key] for key in ("title", "message", "state", "irreversible", "source_url", "verified_on")}
             for row in rules if row["field"] in fields]
    if not shown:
        return item
    return {**item, "rules": shown, "irreversible": any(row["irreversible"] for row in shown)}


def prefilled(item, found):
    """A list-style declaration keeps being asked, with what was found filled in."""
    hint = next((row for row in found if row["key"] == item["key"]), None)
    if not hint or item["key"] not in repo_hints.PARTIAL:
        return item
    try:
        value = clean(item["key"], hint["value"])
    except ValueError:
        return item
    return {**item, "default": value,
            "hint": f"{item['hint']}\n{repo_hints.PARTIAL_NOTE}（根拠: {'、'.join(hint['evidence'][:3])}）"}


def platforms_of(values):
    value = values.get("platforms", "")
    return [] if value in ("", PENDING) else value.split(",")


# 「まず登録だけ」（`start --quick`）で後回しにする回。どれも登録後に `start --app <ID> --missing` で答えられる
# （TRACKED に入っている）質問だけで、ストアでアプリを作る前に決める値（ID・言語・無料/有料・価格）は含めない。
LATER_ROUNDS = ("regions", "pages", "contacts", "listing", "testers", "declare_data", "declare_detail", "declare_content",
                "declare_access", "declare_export", "apple_listing")


def asked_rounds(quick=False):
    """The rounds asked before registering, as positions in ROUNDS."""
    return [number for number, (key, _, _) in enumerate(ROUNDS) if not (quick and key in LATER_ROUNDS)]


def current_round(values, quick=False):
    # フォルダは入口の必須項目。ほかの回答があっても、選ばれるまで先へ進まない。
    if values.get("repo", PENDING) == PENDING:
        return 0
    for number in asked_rounds(quick):
        if any(item["key"] not in values and applies(item, values) for item in ROUNDS[number][2]):
            return number
    return None


def deferred(values):
    """The later rounds that still have a question for this app, by title."""
    return [title for key, title, items in ROUNDS
            if key in LATER_ROUNDS and any(unanswered(item, values) for item in items)]


def blockers(values):
    missing = [FIELDS[key]["title"] for key in required(values) if values.get(key, PENDING) == PENDING
               or key == "bundle_confirm" and values.get(key) != "yes"]
    bundle = values.get("bundle", PENDING)
    if bundle != PENDING and bundle_problem(bundle, bundle_platforms(values)):
        missing.append(FIELDS["bundle"]["title"] + "（選んだストアのIDルールに合いません）")
    if bundle != PENDING and not app_id(values):
        missing.append("内部のID（アプリ名にもBundle IDの末尾にも英数字がありません）")
    # An answer checked against the stores chosen then is checked again: a store added later can refuse it
    # (an App Store name needs 2 characters; a language one store does not list).
    for key in ("name", "locales"):
        value = values.get(key, PENDING)
        if value == PENDING or not applies(FIELDS[key], values):
            continue
        try:
            clean(key, value, values)
        except ValueError:
            missing.append(FIELDS[key]["title"] + "（選んだストアでは使えません。答え直してください）")
    return missing


EARLY_ROUNDS = ("repo", "platforms", "ids", "basics", "money", "regions")


def label_of(key, value):
    if value in (None, PENDING):
        return "未定"
    for option in FIELDS[key]["options"]:
        if option["value"] == value:
            return option["label"]
    return value


def confirmation(values):
    """Values to show the person, as they are, before anything is typed into a store. 'change' says whether the store
    lets the value change later: fixed, changeable, or unverified (decide as if it cannot change)."""
    chosen = platforms_of(values)
    play = "android" in chosen
    apple = bool(set(APPLE) & set(chosen))
    rows = [
        {"key": "name", "title": "アプリ名（ストアに出す名前）",
         "value": values.get("name", PENDING) if values.get("name") != PENDING else "未定", "change": "changeable",
         "note": ("Google Playでは後から変更できます。" if play else "")
         + ("App Storeでは審査に提出するまで編集でき、その後は新しい版を作るときに変更できます（公式）。" if apple else ""),
         "source_url": APPLE_INFO if apple else PLAY_CREATE},
        {"key": "app_id", "title": "内部のID（Launch Towerだけで使う。ストアには出ません）", "value": app_id(values) or "未定",
         "change": "changeable", "note": "アプリ名に英数字があればそこから、なければBundle IDの末尾から作ります。", "source_url": ""},
    ]
    shared = values.get("bundle", PENDING)
    shared = "未定" if shared == PENDING else shared
    if apple:
        rows.append({"key": "bundle", "title": "Bundle ID（App Store）" if play else "Bundle ID", "value": shared, "change": "fixed",
                     "note": "ビルドをアップロードした後は変更できません（Apple公式）。", "source_url": APPLE_INFO})
    if play:
        rows.append({"key": "package_name" if apple else "bundle", "title": "パッケージ名（Google Play）" if apple else "パッケージ名",
                     "value": values["package_name"] if split_ids(values) else shared, "change": "fixed",
                     "note": "作成後は変更できず、再利用もできません（Google Play公式）。", "source_url": PLAY_CREATE})
    if apple:
        rows.append({"key": "sku", "title": "SKU（App Store Connect）",
                     "value": "未定" if values.get("sku", PENDING) == PENDING else values["sku"], "change": "fixed",
                     "note": "追加後は変更できません。利用者には見えません（Apple公式）。", "source_url": APPLE_INFO})
    rows += [
        {"key": "default_language", "title": "既定の言語", "value": label_of("default_language", values.get("default_language")),
         "change": "changeable" if apple and not play else "unverified",
         "note": ("App Store Connectではいつでも変更できます（公式）。" if apple else "")
         + ("Google Playで作成後に変更できるかは未確認です。変更できない前提で選びます。" if play else ""),
         "source_url": APPLE_INFO if apple and not play else PLAY_CREATE},
        {"key": "locales", "title": "掲載する言語",
         "value": "未定" if values.get("locales", PENDING) == PENDING and values.get("default_language", PENDING) not in DEFAULT_LANGUAGES
         else " / ".join(f"{name} {'、'.join(locales_of(values, platform))}" for name, platform in
                         (("App Store", "ios"), ("Google Play", "android")) if (apple if platform == "ios" else play)),
         "change": "changeable", "note": "言語は後から足せます。コードは各ストアの公式の一覧に合わせて書き換えます（例　日本語は App Store が ja、Google Play が ja-JP）。",
         "source_url": PLAY_LANGUAGES if play else APPLE_INFO},
    ]
    if play:
        rows += [
            {"key": "app_type", "title": "アプリ / ゲーム", "value": label_of("app_type", values.get("app_type")),
             "change": "changeable", "note": "後から変更できます（Google Play公式）。", "source_url": PLAY_CREATE},
            {"key": "price_type", "title": "無料 / 有料", "value": label_of("price_type", values.get("price_type")),
             "change": "fixed", "note": "一度でも無料で提供すると有料には変更できません。有料から無料へは変更できます（Google Play公式）。",
             "source_url": PLAY_PRICES},
        ]
    return rows


def confirmation_table(rows):
    marks = {"fixed": "変更できない", "changeable": "後から変更できる", "unverified": "未確認（変更できない前提）"}
    lines = ["| 項目 | 値 | 作成後の変更 | 公式 |", "| --- | --- | --- | --- |"]
    lines += [f"| {row['title']} | {row['value']} | {marks[row['change']]}。{row['note']} | {row['source_url'] or '—'} |" for row in rows]
    return "\n".join(lines)


def waits(values):
    """Waiting periods for the chosen stores, from the verified lead-time file. A declared account kind only narrows them."""
    rows = []
    kind = values.get("play_account")
    for platform in platforms_of(values):
        for item in lead_times(platform):
            who = item.get("applies_to")
            if platform == "android" and kind in ("personal", "organization") and who not in (kind, "any"):
                continue
            rows.append(item)
    return rows


BROWSER = "browser"
PERSON = "person"
APPLE_CREATE = "https://developer.apple.com/help/app-store-connect/create-an-app-record/add-a-new-app"
APPLE_APP_ID = "https://developer.apple.com/help/account/identifiers/register-an-app-id"
PLAY_CREATE = "https://support.google.com/googleplay/android-developer/answer/9859152"
PLAY_TESTING = "https://support.google.com/googleplay/android-developer/answer/14151465"
PLAY_SUPPORT = "https://support.google.com/googleplay/android-developer/answer/113477"
PLAY_RATING = "https://support.google.com/googleplay/android-developer/answer/9859655"
APPLE_REVIEW = "https://developer.apple.com/help/app-store-connect/reference/app-information/platform-version-information"
PLAY_SIGNIN = "https://support.google.com/googleplay/android-developer/answer/15748846"


# Read from the store operators' own pages on this day. A waiting period no page stated is written as 未確認.
OWNER_VERIFIED = "2026-12-07"
APPLE_AGREEMENTS = "https://developer.apple.com/help/app-store-connect/manage-agreements/sign-and-update-agreements"
APPLE_PRICE = "https://developer.apple.com/help/app-store-connect/manage-app-pricing/set-a-price"
APPLE_ENROLL = "https://developer.apple.com/help/account/membership/program-enrollment/"
PLAY_DEVICE = "https://support.google.com/googleplay/android-developer/answer/14316361"
APPLE_TRADER = ("https://developer.apple.com/help/app-store-connect/manage-compliance-information/"
                "manage-european-union-digital-services-act-trader-requirements")
PLAY_IDENTITY = "https://support.google.com/googleplay/android-developer/answer/13634888"
PLAY_TRADER = "https://support.google.com/googleplay/android-developer/answer/17594752"


def sells(values):
    """True when the app is paid or has purchases, False when it is neither, None while that is not decided."""
    answers = (values.get("price_type"), values.get("purchases"))
    if answers[0] == "paid" or answers[1] == "yes":
        return True
    return False if answers == ("free", "no") else None


def owner_steps(values):
    """What only the account owner can do, listed before anything else: (text, official page)."""
    steps = []
    platforms = platforms_of(values)
    paid = sells(values)
    if set(APPLE) & set(platforms):
        if values.get("apple_account") == "none":
            steps.append(("Apple Developer Program に加入する（本人確認・支払い・規約は本人。組織は D-U-N-S が必要で、受け取りに最大5営業日、"
                          "Apple への反映にさらに最大2営業日。加入審査の日数は未確認）", APPLE_ENROLL))
        steps.append(("App Store Connect の最新の契約に、アカウントホルダーが同意する（同意するまでアプリを追加できません）", APPLE_CREATE))
        steps.append(("DSA のトレーダー区分を申告する（Business の Compliance。アカウントホルダーか管理者）。EUに配信しなくても申告が必要です。"
                      "トレーダーの場合は、住所・電話・メールが製品ページに表示され、確認書類と支払い口座の情報も求められます。日数は未確認",
                      APPLE_TRADER))
        if paid:
            steps.append(("有料・課金: アカウントホルダーが Paid Apps Agreement に同意する（Business > Agreements。同意は取り消せません）。"
                          "同意していない間は、無料でしか提供できません。日数は未確認", APPLE_AGREEMENTS))
            steps.append(("有料・課金: App Store Connect の Business で、税務と銀行口座の情報を入力する（求められる内容と日数は未確認）", APPLE_PRICE))
    if "android" in platforms:
        if values.get("play_account") == "none":
            steps.append(("Play Console の開発者アカウントを作成する（個人か組織かは作成時に決まる）", ""))
        if values.get("play_account") in ("personal", "none"):
            steps.append(("新しい個人アカウントは、公開前に Play Console のモバイルアプリで端末を確認する（root化していない Android 10 以上の実機）",
                          PLAY_DEVICE))
        organization = values.get("play_account") in ("organization", "none", None, PENDING)
        steps.append(("Play の開発者アカウントの本人確認（氏名・住所・連絡先の確認）を済ませ、最新に保つ。確認できないとアプリが削除されることがあります。"
                      + ("組織は D-U-N-S 番号が必要です（無料の発行は30日の枠として案内されています）。" if organization else "")
                      + "確認にかかる日数は未確認", PLAY_IDENTITY))
        steps.append(("DSA などのトレーダー区分を申告する（Manage account > Account details > About you。全アカウント。"
                      "既存のアカウントは2027年2月1日まで、新規は作成直後）。トレーダーの場合は利用規約のURLが必要で、"
                      "個人アカウントは電話番号と住所が公開されます", PLAY_TRADER))
        steps.append(("Create app の宣言（デベロッパープログラムポリシー・米国輸出法・Play App Signing の利用規約）に同意し、サポート用メールを決める", PLAY_CREATE))
        if paid:
            steps.append(("有料・課金: Google のお支払いプロファイルを作り、税率を設定する。日数は未確認", PLAY_PRICES))
            steps.append(("有料・課金: 受取用の銀行口座を追加して確認する（未確認の口座のままだとアプリが削除されます）。日数は未確認", PLAY_IDENTITY))
    if paid is None:
        steps.append(("有料にするか、アプリ内課金があるかを決める（あれば、契約・税・口座・お支払いプロファイルの手続きが増えます）", ""))
    return steps


def paid_answer(values, key):
    """An answer from the money round, only while the question that leads to it still holds."""
    value = values.get(key, PENDING)
    return value if value != PENDING and applies(FIELDS[key], values) else None


def register_ids(values, what):
    """Right after the app record exists. record-readback matches the console URL against these IDs."""
    return (f"アプリを作成した直後に、{what}を `store-ids {app_id(values) or '<app id>'} --values-json` で登録する"
            "（未登録だと、ストア画面の `record-readback` が失敗します）")


def procedures(values):
    """Store-screen steps and who does each. The agent does the console steps through browser use; only what needs the
    person (sign-in, agreements, payments, secrets, final approval) is theirs. See docs/BROWSER-PROCEDURES.md."""
    steps = [(PERSON, text, page) for text, page in owner_steps(values)]
    platforms = platforms_of(values)
    if {"ios", "macos"} & set(platforms):
        steps.append((BROWSER, "Certificates, Identifiers & Profiles で Explicit App ID を登録する（必要な場合。アカウントホルダーか管理者の権限）", APPLE_APP_ID))
        steps.append((BROWSER, "App Store Connect で New App を作成する（プラットフォーム、名前、言語、Bundle ID、SKU）。入力する前に、確認表の値とSKUを本人に見せ、はいを得てから入力する", APPLE_CREATE))
        steps.append((BROWSER, register_ids(values, "App Store Connect のアプリID（Apple ID）"), APPLE_CREATE))
        steps.append((PERSON, "APIキーを使う場合は、本人が発行してダウンロードする（.p8 は一度しか表示されません。チャットやリポジトリに貼らない）", ""))
    if "android" in platforms:
        steps.append((BROWSER, "Play Console で Create app を実行する。入力する前に、確認表（アプリ名、パッケージ名、既定の言語、アプリかゲームか、無料か有料か）を本人に見せ、はいを得てから、表の値をそのまま入力する", PLAY_CREATE))
        steps.append((BROWSER, register_ids(values, "Play Console の開発者IDとアプリID（アプリを開いたURLの数字）"), PLAY_CREATE))
        if values.get("play_account") in ("personal", None, PENDING):
            steps.append((PERSON, "個人アカウントの場合は、12人のテスターを集めてクローズドテストを始める（待機表示を参照）", PLAY_TESTING))
    if "android" in platforms and values.get("price_type") == "paid":
        steps.append((BROWSER, "Play Console の Monetize with Play > Products > App pricing で、アプリの価格を設定する。"
                      "入力する前に金額を本人に見せる（`play-script <ID>`）", PLAY_PRICES))
    if values.get("purchases") == "yes":
        steps.append((BROWSER, "課金商品をストア画面に作る。`product-script <ID>` の値を使い、Product ID は入力する前に本人が確定する"
                      "（保存後は変更も再利用もできません）", ""))
    plan = values.get("tester_plan")
    if plan in (testers.PLAN_SELF, testers.PLAN_OTHERS) and {"android", "ios"} & set(platforms):
        who = "自分のアカウントだけ" if plan == testers.PLAN_SELF else "自分と知人・協力者"
        steps.append((PERSON, f"テスター（{who}）のメールアドレスを、ストア画面に入力する直前に、あなたから受け取る。"
                      "アドレスはファイル・ログ・コミット・PRに書かず、Launch Towerにも保存しない", ""))
        if "android" in platforms:
            steps.append((BROWSER, "Play Console のテスト画面で、テスター用のメーリング リストを作る（名前は "
                          f"`{testers.list_name(app_id(values) or 'app')}` を使う）。受け取ったアドレスだけを入力し、"
                          "保存後に件数を読み戻す（アドレス自体は記録しない）", PLAY_TESTING))
    steps += [(BROWSER, text, page) for text, page in regions.steps(values, platforms)]
    chosen_contacts = contacts.decision(values)
    if chosen_contacts["public"] == "pending" or chosen_contacts["private"] == "pending":
        steps.append((PERSON, "ストアの連絡先メールの方針を決める（最も早いのはPlay開発者アカウントの作成時、遅くともレーティング質問票・"
                      "ストア掲載・サポートページ・審査提出の前）。アドレス自体はここに入力しない", PLAY_SUPPORT))
    else:
        if chosen_contacts["ready"] != "ready":
            for item in contacts.create_steps(chosen_contacts):
                steps.append((PERSON, item["text"], ""))
        steps.append((PERSON, "連絡先メールのアドレスを、ストア画面に入力する直前に、あなたから受け取る。"
                      "アドレスはファイル・ログ・コミット・PRに書かず、Launch Towerにも保存しない", ""))
        if "android" in platforms:
            steps.append((BROWSER, "Play Console のコンテンツのレーティング質問票に、受け取った連絡先を入力する（IARCとの連絡に使われる）。"
                          "入力後は、アドレスを記録せず、保存できたことだけを読み戻す", PLAY_RATING))
            steps.append((BROWSER, "Play Console の Store settings > Store listing contact details に、サポートメールを入力する（ストアに表示される）", PLAY_SUPPORT))
        if {"ios", "macos"} & set(platforms):
            steps.append((BROWSER, "App Store Connect の App Review 情報に、連絡先の氏名・メール・電話（+国番号つき）を入力する。審査提出の前。"
                          "認証ランナーから LAUNCHTOWER_REVIEW_CONTACT_FIRST_NAME・LAST_NAME・PHONE・EMAIL を渡せば、"
                          "`draft` と `review-contact` がAPIで保存して読み戻す（値は保存しない）", APPLE_REVIEW))
    if values.get("app_access") == "required":
        steps.append((PERSON, "審査用のアカウントを用意する（審査中に失効しないもの。2段階認証を審査で避けられること）。"
                      "ユーザー名とパスワードは、質問票・ファイル・ログ・コミット・PRに書かず、Launch Towerにも保存しない", ""))
        if {"ios", "macos"} & set(platforms):
            steps.append((BROWSER, "App Store Connect の App Review 情報の Sign-in required に、審査用アカウントを入れる。"
                          "認証ランナーから LAUNCHTOWER_REVIEW_SIGNIN_NAME・LAUNCHTOWER_REVIEW_SIGNIN_PASSWORD を渡せば、"
                          "`draft` と `review-signin` がAPIで保存する（ユーザー名は読み戻す。パスワードは送るだけで読み戻さない）", APPLE_REVIEW))
        if "android" in platforms:
            steps.append((BROWSER, "Play Console の App content > App access の Sign-in details に、審査用アカウントと英語の手順を入力する"
                          "（最大5組。書き込むAPIがないためブラウザで行う）。値は入力する直前にあなたから受け取り、保存できたことだけを読み戻す",
                          PLAY_SIGNIN))
    chosen_listing = listing_copy.decision(values)["choice"]
    if chosen_listing == "draft":
        steps.append((BROWSER, "掲載文（アプリ名・短い説明・詳しい説明・新機能）の下書きを、アプリのREADME・ソース・既存資料だけを根拠に作る。"
                      "書く内容: " + " ".join(f"【{store}】{listing_copy.write_text(store)}。" for store in listing_copy.limits_for(values))
                      + " 守る条件: " + "。".join(listing_copy.RULES) + "。保存したら `scripts/metadata-audit.py` を通す", ""))
        steps.append((PERSON, "掲載文の下書きを読んで確認する（確認するまで承認済みにしない。ストアへの入力・公開は、確認のあと）", ""))
    elif chosen_listing in ("later", "pending"):
        steps.append((PERSON, "掲載文を下書きにするか自分で書くかを決める（ストアの掲載を入力する前まで）", ""))
    steps.append((BROWSER, "審査に必要な残りの入力（App Privacy、Data safety、年齢、価格・地域、掲載内容など）は、`resume` が示す項目ごとにブラウザ操作で入力する", ""))
    steps.append((PERSON, "審査への提出と公開は、版ごとの承認（`approval-packet`）のあと、本人の承認で実行する", ""))
    chosen = pages.decision(values)
    if chosen["place"] == "later":
        steps.append((PERSON, "プライバシーポリシーとサポートページの置き場所を決める。" + pages.WHEN, ""))
    elif chosen["place"] == "github_pages" and chosen["status"] != "live":
        for item in pages.connection_steps(pages.connect_method(values), pages.connection_signals(values.get("repo") if values.get("repo") != PENDING else None)):
            steps.append((BROWSER if item["who"] == "browser" else PERSON, item["text"], pages.DOCS))
        for item in pages.publish_steps():
            steps.append((BROWSER if item["who"] == "browser" else PERSON, item["text"], pages.DOCS))
        steps.append((PERSON, "公開できたら、公開URLを掲載原稿に書く（ここには入力しない）。" + pages.WHEN, ""))
    elif chosen["status"] != "live":
        steps.append((PERSON, "サポートページとプライバシーポリシーを公開する（URLは掲載原稿に書く。ここには入力しない）。" + pages.WHEN, ""))
    return [{"who": who, "text": text, "official_page": page} for who, text, page in steps]


def your_tasks(values):
    """Every store-screen step, worded with who does it. The Mac app shows this list as it is."""
    label = {BROWSER: "ブラウザ操作で進める：", PERSON: "本人：" }
    return [label[step["who"]] + step["text"] for step in procedures(values)]


def git_output(repo, *argv):
    result = subprocess.run(["git", "-C", str(repo), *argv], capture_output=True, text=True, timeout=20, check=False,
                            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    return result.returncode, result.stdout.strip()


def source_state(repo):
    """Whether the app's source has a copy outside this machine. Read-only: no fetch, no network, no remote address is kept."""
    try:
        code, inside = git_output(repo, "rev-parse", "--is-inside-work-tree")
        if code or inside != "true":
            return {"state": "no_git", "count": 0}
        _, remotes = git_output(repo, "remote")
        if not remotes:
            return {"state": "no_remote", "count": 0}
        _, changed = git_output(repo, "status", "--porcelain")
        if changed:
            return {"state": "uncommitted", "count": len(changed.splitlines())}
        code, upstream = git_output(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
        if code or not upstream:
            return {"state": "no_upstream", "count": 0}
        code, ahead = git_output(repo, "rev-list", "--count", "@{u}..HEAD")
        if code or not ahead.isdigit():
            return {"state": "unknown", "count": 0}
        return {"state": "unpushed", "count": int(ahead)} if int(ahead) else {"state": "ok", "count": 0}
    except (OSError, subprocess.SubprocessError):
        return {"state": "unknown", "count": 0}


SOURCE_MESSAGES = {
    "no_git": "このフォルダはGit管理されていません。バックアップがなく、クラウド環境や端末が消えるとソースを失います。"
              "`git init` で履歴を作り、非公開（Private）のリモートへ push する構成を勧めます。",
    "no_remote": "Gitのリモートが設定されていません。ソースがこの端末・環境の中にしかなく、失われる可能性があります。"
                 "非公開（Private）のリモートを作って push してください（作成と push は本人が承認して実行します）。",
    "uncommitted": "コミットされていない変更が{count}件あります。コミットして push するまで、リモートには残りません。",
    "no_upstream": "現在のブランチにpush先（追跡先）がありません。`git push -u origin <ブランチ名>` で非公開リモートへ送ってください。",
    "unpushed": "pushされていないコミットが{count}件あります。pushするまで、リモートには残りません。",
    "unknown": "Gitの状態を確認できませんでした。手元で `git status` を確認し、リモートへ push 済みか確かめてください。",
}


def notes(values, number):
    result = []
    repo = values.get("repo")
    if repo not in (None, PENDING):
        source = source_state(repo)
        if source["state"] in SOURCE_MESSAGES:
            result.append(SOURCE_MESSAGES[source["state"]].format(count=source["count"]))
    if number not in (None, 99) and ROUNDS[number][0] == "ids" or values.get("bundle") not in (None, PENDING):
        result.append(IRREVERSIBLE)
    if "android" in platforms_of(values) and values.get("price_type") in (None, PENDING, "free"):
        result.append(FREE_PAID)
    if {"ios", "macos"} & set(platforms_of(values)) and values.get("mac") == "no":
        result.append("iOS/macOSのビルドにはMacが必要です。Claude CodeならMacを接続、またはMacで直接実行してください。")
    if values.get("framework") == "flutter" and values.get("repo") not in (None, PENDING):
        result.append("ガードで指摘されやすい点（暗号化の申告、R8、アプリ内のポリシーリンク、署名鍵の除外）は "
                      "`fix-plan --repo <フォルダ>` で、ファイルを変えずに修正案を確認できます。")
    result += testers.notes(values, waits(values))
    if values.get("tester_plan") == PENDING or number == 99 and values.get("tester_plan") is None:
        result.append("テスターが未定です。" + TESTER_HINT)
    if "contact_public" in values or number == 99:
        result += contacts.notes(values, app_id(values))
    if "listing_copy" in values or number == 99:
        result += listing_copy.notes(values)
    if "distribution" in values or number == 99:
        result += regions.notes(values, platforms_of(values))
    if "data" in values or number == 99:
        result += declaration_notes(values)
    if values.get("pages_place") in ("later", PENDING):
        result.append(pages.summary(values)["message"])
    if values.get("pages_place") == "github_pages":
        repo = values.get("repo")
        result.append(pages.plan_fact()["message"] + "アプリ本体は非公開のまま、ページ専用の公開リポジトリを別に作る構成を勧めます。")
        method = pages.connect_method(values)
        if method in (None, "later") or values.get("pages_status") != "live":
            result.append("GitHubとのつなぎ方: " + dict(pages.CONNECT).get(method, "未選択")
                          + "。ページの公開（push・Pages有効化・公開URLの確認）は外部への公開なので、承認を得てから行います。")
        if method is not None and method != "later":
            problems = pages.connection_problems(method, pages.connection_signals(repo if repo not in (None, PENDING) else None))
            result += [item["message"] for item in problems if item["code"] != "push_and_pages_unverified"]
    return result


def declaration_notes(values):
    asked = [key for key in APP_DECLARATIONS if applies(FIELDS[key], values)]
    open_items = [FIELDS[key]["title"] for key in asked if values.get(key, PENDING) == PENDING]
    result = []
    if open_items:
        result.append("申告が未定です: " + "、".join(open_items) + "。未定のままでも登録できますが、提出前の確認リストに残ります。")
    if values.get("account_creation") == "yes":
        result.append("アプリ内でアカウントを作れる場合、アプリ内の削除の導線と、削除を依頼できるWebページが両ストアで必要です。")
    if values.get("app_access") == "required":
        result.append("審査用のログイン情報は、ここにもファイルにも書きません。Appleは認証ランナーの環境変数から `review-signin` で、"
                      "Playはストア画面に入力する直前にあなたから受け取ってブラウザで反映します。")
    if "android" in platforms_of(values) and values.get("regulated") not in (None, PENDING):
        assessment = play_account.assess(values.get("play_account"), values["regulated"])
        if assessment["state"] != "ok":
            result.append(("【止める】" if assessment["state"] == "blocked" else "") + assessment["message"])
    if {"ios", "macos"} & set(platforms_of(values)) and (values.get("sensitive_content") == "some" or values.get("ugc") == "yes"
                                                           or values.get("age") == "children"):
        result.append("Appleの年齢制限の回答は自動では作れません。掲載原稿フォルダの apple_declarations.json に ageRating を書きます。")
    return result


def recommended_pages(item, values):
    """The place question, with the option that fits this app's folder marked. Read-only, no network."""
    repo = values.get("repo")
    if item["key"] != "pages_place":
        return item
    if repo in (None, PENDING):
        return pages.labelled_options(item, pages.DEFAULT_PLACE)
    return pages.labelled_options(item, pages.recommend(repo)["place"])


def default_answers(draft):
    """Answers for the current round's questions that name a default. `start --accept-defaults` saves these, so Enter alone
    takes GitHub Pages. A question without a default is left for the person."""
    values = draft.get("answers", {})
    number = current_round(values)
    if number is None:
        return {}
    items = [recommended_pages(item, values) for item in ROUNDS[number][2] if unanswered(item, values)]
    repo = values.get("repo")
    if repo not in (None, PENDING):
        found = suggestions(repo)
        items = [prefilled(item, found) for item in items]
    # A list-style declaration filled in from the folder is only what was found, not the whole list: it is shown as the
    # starting value but never saved unseen.
    return {item["key"]: item["default"] for item in items if item.get("default") and item["key"] not in repo_hints.PARTIAL}


def unanswered(item, values):
    if item["key"] == "repo":
        return values.get("repo", PENDING) == PENDING
    return item["key"] not in values and applies(item, values)


def report(draft, screen=False):
    """What `start` returns. `screen` leaves out what only the CLI reader uses and takes seconds to work out: the console
    procedures, the page and source state, the suggestions, the dependency scan and the tool checks."""
    values = draft.get("answers", {})
    quick = bool(draft.get("quick"))
    number = current_round(values, quick)
    repo = values.get("repo")
    result = {"answers": values, "waits": waits(values), "id_rules": id_rules(platforms_of(values)),
              "procedures": [] if screen else procedures(values),
              "owner_steps": [{"text": text, "official_page": page, "verified_on": OWNER_VERIFIED if page else ""}
                              for text, page in owner_steps(values)] if platforms_of(values) else [],
              "pages": pages.summary(values, repo if repo not in (None, PENDING) else None)
              if not screen and ("pages_place" in values or repo not in (None, PENDING)) else None,
              "listing_copy": listing_copy.summary(values) if "listing_copy" in values else None,
              "distribution": regions.summary(values, platforms_of(values)) if "distribution" in values else None,
              "source": source_state(repo) if not screen and repo not in (None, PENDING) else None, "your_tasks": your_tasks(values),
              "contacts": contacts.summary(values, app_id(values))
              if "contact_public" in values else None,
              "undecided": [FIELDS[key]["title"] for key, value in values.items() if value == PENDING],
              "quick": quick, "deferred": deferred(values) if quick else []}
    if (number is None or ROUNDS[number][0] not in EARLY_ROUNDS) and values.get("name") not in (None, PENDING):
        rows = confirmation(values)
        result.update(confirmation=rows, confirmation_table=confirmation_table(rows))
    found = suggestions(repo) if repo not in (None, PENDING) else []
    if not screen and repo not in (None, PENDING):
        # 下書きは根拠つきの参考。回答には自動で入れない。
        result["suggestions"] = found
        result["dependencies"] = dependencies.scan(repo)
    rows = proposal(draft) if repo not in (None, PENDING) and draft.get("reviewed") != repo else []
    if any("Launch Towerの既定" not in row["evidence"] for row in rows):
        shown = {row["key"] for row in rows}
        result.pop("confirmation", None)
        result.pop("confirmation_table", None)
        result.update(state="review", round=None, blockers=[], notes=notes(values, 1), proposal=rows,
                      later=[item["title"] for _, _, items in ROUNDS for item in items
                             if item["key"] not in shown and unanswered(item, values)],
                      next="推奨値と根拠を確認し、`start --adopt-proposal` で採用します。直す項目は `--answers-json` を一緒に指定します。")
    elif number is None:
        missing = blockers(values)
        result.update(state="ready" if not missing else "incomplete", round=None, blockers=missing,
                      notes=notes(values, 99),
                      next="`start --finish` で登録用ファイルを作り、内容を確認してから `start --register` で登録します。"
                      if not missing else "未定の項目に答えると登録用ファイルを作れます。")
    else:
        key, title, items = ROUNDS[number]
        shown = asked_rounds(quick)
        result.update(state="in_progress", blockers=[], notes=notes(values, number),
                      round={"number": shown.index(number) + 1, "of": len(shown), "key": key, "title": title,
                             "questions": [with_rules(prefilled(recommended_pages(item, values), found), result["id_rules"])
                                           for item in items if unanswered(item, values)]},
                      next="`start --answers-json '{...}'` で、この回の質問に答えてください。「未定」でも進めます。")
    if not screen and ("mac" in values or {"ios", "macos"} & set(platforms_of(values))):
        result["environment"] = tool_checks(platforms_of(values))
    return result


COMMANDS = {
    "ios": (["flutter", "build", "ipa", "--release", "--build-name", "{version}", "--build-number", "{build}"],
            "build/ios/ipa/*.ipa"),
    "android": (["flutter", "build", "appbundle", "--release", "--build-name", "{version}", "--build-number", "{build}"],
                "build/app/outputs/bundle/release/app-release.aab"),
}


def files(values):
    """The profile and release records this draft would register. Nothing here is written to the workspace."""
    missing = blockers(values)
    if missing:
        raise ValueError("先に答える項目があります。" + "、".join(missing))
    app = app_id(values)
    method = values["framework"]
    targets = {}
    for platform in platforms_of(values):
        target = {"bundle": store_bundle(values, platform), "build_method": method, "locales": locales_of(values, platform)}
        if method == "flutter" and platform in COMMANDS:
            target["build_command"] = COMMANDS[platform][0]
        if platform == "android":
            target["store_id"] = target["bundle"]
            if values.get("play_account") in play_account.KIND_KEYS:
                target["play_account"] = values["play_account"]
        else:
            if values.get("sku", PENDING) != PENDING:
                target["sku"] = values["sku"]
            if values.get("apple_category", PENDING) != PENDING:
                target["categories"] = values["apple_category"].split(",")
            if values.get("copyright_holder", PENDING) != PENDING:
                target["copyright_holder"] = values["copyright_holder"]
        for key in ("default_language", "app_type", "price_type"):
            if values.get(key, PENDING) != PENDING and (platform == "android" or key != "app_type"):
                target[key] = values[key]
        if paid_answer(values, "base_territory"):
            target["base_territory"] = values["base_territory"]
        if paid_answer(values, "products"):
            chosen_products = products.for_store(products.parse(values["products"], platforms_of(values)), platform)
            if chosen_products:
                target["products"] = chosen_products
        targets[platform] = target
    for target in targets.values():
        for key in ("tester_plan", "tester_count", "tester_emails"):
            if values.get(key) not in (None,):
                target[key] = values[key]
    for target in targets.values():
        for key in ("listing_copy", "listing_languages", "listing_tone"):
            if values.get(key) not in (None,):
                target[key] = values[key]
    for target in targets.values():
        for key in ("contact_public", "contact_private", "contact_ready"):
            if values.get(key) not in (None,):
                target[key] = values[key]
    for target in targets.values():
        if values.get("distribution") is not None:
            target["distribution"] = values["distribution"]
        if values.get("distribution") == "specific" and values.get("distribution_countries", PENDING) != PENDING:
            target["distribution_countries"] = values["distribution_countries"].split(",")
    for platform, target in targets.items():
        declared = {key: values[key] for key in APP_DECLARATIONS if values.get(key, PENDING) != PENDING
                    and (key != "encryption" or platform != "android")}
        if declared:
            target["declarations"] = declared
    chosen = pages.decision(values)
    for target in targets.values():
        target["public_pages"] = chosen["place"]
        target["public_pages_status"] = chosen["status"]
        if chosen["place"] == "github_pages" and pages.connect_method(values):
            target["public_pages_connect"] = pages.connect_method(values)
    profile = {"id": app, "name": values["name"], "repo": values["repo"], "targets": targets}
    releases = {}
    for platform in targets:
        base = {"app": app, "platform": platform, "version": values["version"], "build": values["build"],
                "metadata": f"{LISTING_DIR}/{platform}", "pack": PACK_DIR}
        if method == "flutter" and platform in COMMANDS:
            base["artifact_pattern"] = str(Path(values["repo"]) / COMMANDS[platform][1])
        asked = {"purchases": values["purchases"] == "yes"} if values.get("purchases") in ("yes", "no") else {}
        price = "free" if values.get("price_type") == "free" else paid_answer(values, "base_price")
        if price:
            asked["price"] = price
        releases[f"release-{platform}-production.json"] = {**base, "track": "production",
                                                          # `start` は新規アプリ用なので初回。公開は、承認後に本人が行う
                                                          # 手動を既定にし、確認リスト（intake）で変えられる。
                                                          "first": True, "publication": "manual", **asked,
                                                          **regions.release_fields(values, platform, "production")}
        if platform == "android" and values.get("play_account") != "organization":
            releases["release-android-closed.json"] = {**base, "track": "closed",
                                                       **regions.release_fields(values, platform, "closed")}
    return app, profile, releases


LISTING_DIR = "listing"
PACK_DIR = "pack"
DEFAULT_LOCALES = ("ja",)
REVIEW_NOTES = "review_information/notes.txt"
# The limits come from listing_copy, which a test keeps equal to scripts/metadata-audit.py, so the labels follow them.
_APPLE_LIMITS, _GOOGLE_LIMITS = listing_copy.LIMITS["apple"], listing_copy.LIMITS["google"]
# The caption copy `screenshot-compose` draws (delivery/compose.py CAPTIONS_FILE; a test keeps the two equal). Optional:
# a release that composes no screenshots leaves it empty.
CAPTIONS_FILE = "screenshot_captions.json"
CAPTIONS_SCAFFOLD = '{\n  "version": 1,\n  "captions": {}\n}\n'
# One file per value the store draft takes. The names are the ones `stores.py` reads and `scripts/metadata-audit.py` audits.
LISTING_FIELDS = {
    "apple": (("name", f"アプリ名（2〜{_APPLE_LIMITS['name']}文字）"), ("subtitle", f"サブタイトル（{_APPLE_LIMITS['subtitle']}文字まで）"),
              ("description", f"説明（{_APPLE_LIMITS['description']}文字まで）"),
              ("keywords", f"キーワード（カンマ区切り、{_APPLE_LIMITS['keywords']}バイトまで）"),
              ("promotional_text", f"プロモーション用テキスト（{_APPLE_LIMITS['promotional_text']}文字まで、任意）"),
              ("support_url", "サポートページの公開URL"), ("privacy_url", "プライバシーポリシーの公開URL"),
              ("marketing_url", "マーケティングURL（任意）")),
    "android": (("name", f"アプリ名（{_GOOGLE_LIMITS['name']}文字まで）"),
                ("short_description", f"短い説明（{_GOOGLE_LIMITS['short_description']}文字まで）"),
                ("full_description", f"詳しい説明（{_GOOGLE_LIMITS['description']}文字まで）"), ("privacy_url", "プライバシーポリシーの公開URL")),
}
NOT_COVERED = ("Appleの年齢制限と暗号化は、`start` の申告の回答から作ります（当てはまる内容がない場合）。当てはまる内容がある場合や、"
               "基準の地域を指定する場合は、`apple_declarations.json` を各ストアの原稿フォルダに書きます。",
               "Appleのカテゴリと著作権表示の権利者名は、`start` の最後の回で答えます（ファイルには書きません）。",
               f"掲載画像は `{PACK_DIR}/` に、素材パック（`02_images/` と `07_submission/image-manifest.json`）として置きます。")


def listing_files(values):
    """Empty listing files for each chosen store, so the release records can name a listing folder from the start.
    Paths are relative to the folder `start --finish` writes into. The caller never overwrites a file that exists."""
    result = {}
    for platform in platforms_of(values):
        root = f"{LISTING_DIR}/{platform}"
        for locale in locales_of(values, platform):
            for name, _ in LISTING_FIELDS[family(platform)]:
                result[f"{root}/{locale}/{name}.txt"] = ""
            result[f"{root}/{locale}/{CAPTIONS_FILE}"] = CAPTIONS_SCAFFOLD
        if platform != "android":
            result[f"{root}/{REVIEW_NOTES}"] = ""
        if paid_answer(values, "products"):
            items = products.parse(values["products"], platforms_of(values))
            for name in products.text_files(items, platform, locales_of(values, platform)):
                result[f"{LISTING_DIR}/{name}"] = ""
    result[f"{LISTING_DIR}/README.md"] = listing_readme(values)
    return result


def listing_readme(values):
    lines = ["# 掲載原稿", "",
             "`start --finish` が作った空の原稿です。各ファイルに値を1つずつ書きます。連絡先のメールや電話、認証情報は書きません。",
             "書いたら `resume <ID> --prepare` で監査します。空のままのファイルは監査で指摘されます。", ""]
    for platform in platforms_of(values):
        lines += [f"## {platform}（`{platform}/<言語>/`）", ""]
        guide = dict(listing_copy.WRITE["google" if platform == "android" else "apple"])
        lines += [f"- `{name}.txt` {title}" + (f"。{guide[key]}" if (key := name.replace("full_", "")) in guide else "")
                  for name, title in LISTING_FIELDS[family(platform)]]
        lines.append(f"- `{CAPTIONS_FILE}` スクリーンショットのキャプション（任意。`screenshot-compose` が使う。"
                     "画像番号ごとに headline と subtitle。書いていない言語は加工できず、機械翻訳では埋めない）")
        if platform == "android":
            lines.append(f"- `{CAPTIONS_FILE}` の `feature.catchphrase` フィーチャーグラフィックのキャッチコピー（任意。"
                         "`screenshot-compose feature` が `name.txt` と一緒に使う。入れない場合は null）")
        if platform != "android":
            lines.append(f"- `{platform}/{REVIEW_NOTES}` 審査メモ（4000文字まで。初回の提出では必須）")
        lines.append("")
    lines += ["## この雛形に含まれないもの", "", *[f"- {item}" for item in NOT_COVERED], ""]
    return "\n".join(lines)


# Store-side IDs that only exist after the person has created the app record in the store.
# None of them is a secret. Keys, tokens and passwords are never accepted here.
HEX64 = re.compile(r"(?:[A-Fa-f0-9]{2}:?){31}[A-Fa-f0-9]{2}\Z")
UUID = re.compile(r"[A-Fa-f0-9]{8}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{12}\Z")
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
STORE_IDS = {
    "apple": {
        "store_id": (re.compile(r"[0-9]{5,15}\Z"), "アプリのApple ID（数字）",
                     "App Store Connectで本人がアプリを作成した後、そのアプリの情報画面で確認します。画面の表示名は変わることがあります。"),
        "team_id": (re.compile(r"[A-Z0-9]{10}\Z"), "配布チームID（10桁の英数字）",
                    "Apple Developerのアカウント情報（Membership）で確認します。"),
        "provider": (TOKEN, "配信プロバイダ名", "Transporterで入稿する場合の配信プロバイダ。管理画面だけで進める場合は不要です。"),
        "issuer_id": (UUID, "APIキーのIssuer ID", "App Store ConnectでAPIキーを発行する画面に表示されます。キー本体ではありません。"),
        "transporter_key_id": (re.compile(r"[A-Z0-9]{10}\Z"), "APIキーのキーID（10桁）",
                               "APIキーの一覧に表示されるキーIDです。キー本体（.p8）は入力しません。"),
    },
    "android": {
        "play_console_developer_id": (re.compile(r"[0-9]{1,24}\Z"), "Play Consoleの開発者ID（数字）",
                                      "Play Consoleでアプリを開いたときのURL /console/.../developers/<開発者ID>/app/<アプリID> の数字です。"),
        "play_console_app_id": (re.compile(r"[0-9]{1,24}\Z"), "Play ConsoleのアプリID（数字）",
                                "同じURLの app/ の後ろの数字です。"),
        "signer_sha256": (HEX64, "アップロード証明書のSHA-256（64桁の16進数）",
                          "Play Consoleのアプリの署名の画面に表示される公開情報です。キーストアやパスワードではありません。"),
        "bundletool": (None, "bundletool の JAR の場所（絶対パス）", "本人が取得したJARのパス。ファイルの中身は読み込みません。"),
        "provider": (TOKEN, "Play Consoleのアカウント名の識別子", "プロファイル内で使う半角の識別子（例 my-play-account）。"),
        "auth_env": (re.compile(r"[A-Z_][A-Z0-9_]{0,63}\Z"), "認証情報を渡す環境変数の名前",
                     "サービスアカウント鍵のJSON（1Passwordから `op run` で中身を渡すか、ファイルの場所）を入れる環境変数の「名前」だけを登録します。値やJSONは入力しません。"),
    },
}


def family(platform):
    return "android" if platform == "android" else "apple"


def id_guide(profile):
    """What is still missing per platform, with where the person finds it. Only names and places, no values."""
    result = {}
    for platform, target in profile["targets"].items():
        fields = STORE_IDS[family(platform)]
        result[platform] = {
            "set": sorted(key for key in fields if target.get(key)),
            "missing": [{"key": key, "title": title, "where": where}
                        for key, (_, title, where) in fields.items() if not target.get(key)
                        and not (platform == "android" and key == "store_id")],
        }
    return result


def apply_ids(profile, values):
    """The profile with the given store IDs filled in. An ID that is already set is never changed here."""
    if not isinstance(values, dict) or not values or values.keys() - profile["targets"].keys():
        raise ValueError("プロファイルにある対象ストア（ios・android・macos）ごとに値を指定してください。")
    updated = json.loads(json.dumps(profile))
    for platform, given in values.items():
        fields = STORE_IDS[family(platform)]
        if not isinstance(given, dict) or not given or given.keys() - fields.keys():
            raise ValueError(f"{platform}に登録できる項目は {', '.join(fields)} です。")
        target = updated["targets"][platform]
        for key, value in given.items():
            if not isinstance(value, str) or len(value) > 400 or any(not c.isprintable() for c in value):
                raise ValueError("値の形式を確認してください。")
            value = value.strip()
            pattern = fields[key][0]
            if key == "bundletool":
                path = Path(value).expanduser()
                if not path.is_absolute() or path.suffix != ".jar" or not path.is_file():
                    raise ValueError("bundletool は存在するJARの絶対パスで指定してください。")
                value = str(path)
            elif not pattern.match(value):
                raise ValueError(f"{fields[key][1]}の形式を確認してください。")
            if target.get(key) and target[key] != value:
                raise ValueError(f"{key} はすでに登録されています。変更する場合は設定ファイルを直して register と release をやり直してください。")
            target[key] = value
    for target in updated["targets"].values():
        if target["platform"] == "android" and not target.get("store_id"):
            target["store_id"] = target["bundle"]
    return updated


# 登録済みのアプリに、後から加わった質問だけを足す（`start --app <ID> --missing`）。
# 答えがプロファイルの対象ストアに保存される質問だけが対象で、すでに保存した値は上書きしない。
SAME_KEY = ("default_language", "app_type", "price_type", "sku", "copyright_holder", "base_territory", "distribution",
            "tester_plan", "tester_count", "tester_emails", "listing_copy", "listing_languages", "listing_tone",
            "contact_public", "contact_private", "contact_ready")
RENAMED = {"public_pages": "pages_place", "public_pages_status": "pages_status", "public_pages_connect": "pages_connect"}
LISTS = {"categories": "apple_category", "distribution_countries": "distribution_countries"}


# プロファイルのキーごとの「まだ決めていない・まだ終わっていない」値。案件を止める値なので、答えが決まったら
# `start --app <ID> --missing` で進められるよう、未回答と同じに扱う。ここにない値（決まった答え）は上書きしない。
OPEN_VALUES = {"public_pages": ("later", "undecided"), "public_pages_status": ("planned", "later", "undecided"),
               "public_pages_connect": ("later", "undecided"), "contact_public": (PENDING,), "contact_private": (PENDING,),
               "contact_ready": ("to_create", PENDING), "tester_plan": (PENDING,), "tester_emails": ("later", PENDING),
               "listing_copy": ("later", PENDING)}


def is_open(key, value):
    return value in (None, "") or value in OPEN_VALUES.get(key, ())


def _saved_answers(profile):
    """プロファイルに保存済みの答えを、質問のキーで返す（質問ごとに最初に見つかった値）。まだ決めていない値は返さない。"""
    found = {}
    for target in profile["targets"].values():
        for key in SAME_KEY:
            if not is_open(key, target.get(key)):
                found.setdefault(key, target[key])
        for key, name in RENAMED.items():
            if not is_open(key, target.get(key)):
                found.setdefault(name, target[key])
        for key, name in LISTS.items():
            if target.get(key):
                found.setdefault(name, ",".join(target[key]))
        for key, value in target.get("declarations", {}).items():
            found.setdefault(key, value)
        if target.get("locales"):
            found.setdefault("locales", ",".join(target["locales"]))
    return found


TRACKED = (*SAME_KEY, *RENAMED.values(), *LISTS.values(), *APP_DECLARATIONS, "locales")


def _identity_values(profile, release):
    targets = profile["targets"]
    values = {"platforms": ",".join(targets), "name": profile["name"], "repo": profile["repo"],
              "framework": next(iter(targets.values()))["build_method"], "bundle_confirm": "yes",
              "version": release["version"], "build": release["build"]}
    apple = [target["bundle"] for platform, target in targets.items() if platform != "android"]
    android = targets.get("android", {}).get("bundle")
    values["bundle"] = apple[0] if apple else android
    if apple and android:
        values["package_name"] = android if android != apple[0] else SAME
    return values


def _open_questions(profile, release):
    saved = _saved_answers(profile)
    values = {**_identity_values(profile, release), **saved}
    return values, [item for _, _, items in ROUNDS for item in items
                    if item["key"] in TRACKED and item["key"] not in saved and applies(item, values)]


def missing_questions(profile, release):
    values, items = _open_questions(profile, release)
    return values, [recommended_pages(item, values) for item in items]


def open_keys(profile, release):
    """The keys `--missing` asks, in its order. Unlike `missing_questions` it reads nothing from the app folder."""
    return [item["key"] for item in _open_questions(profile, release)[1]]


def missing_report(profile, release):
    _, questions = missing_questions(profile, release)
    return {"app": profile["id"], "missing": questions,
            "next": ("`start --app %s --missing --answers-json '{...}'` で答えると、まだ答えていない項目だけがプロファイルへ足されます。"
                     "すでに保存した値は変わりません。" % profile["id"]) if questions else "足りない質問はありません。"}


def apply_missing(profile, release, answers):
    """未回答の質問への答えを、プロファイルへ足す。答え済みの項目は、聞かず・変えず・結果に出す。"""
    values, questions = missing_questions(profile, release)
    asked = {item["key"] for item in questions}
    if not isinstance(answers, dict) or not answers:
        raise ValueError("表示された質問の項目だけを回答してください。")
    unknown = answers.keys() - FIELDS.keys()
    if unknown:
        raise ValueError("表示された質問の項目だけを回答してください。")
    # 答えに連動する質問（公開用の連絡先 → 審査用の連絡先など）も、同じ呼び出しで受け取る。
    saved = _saved_answers(profile)
    given = {**values, **{key: value for key, value in answers.items() if key in asked and isinstance(value, str)}}
    asked |= {key for key in answers if key in TRACKED and key not in saved and applies(FIELDS[key], given)}
    kept = sorted(key for key in answers if key not in asked)
    fresh = {key: answers[key] for key in answers if key in asked}
    updated = json.loads(json.dumps(profile))
    if not fresh:
        return updated, [], kept
    merged = dict(values)
    for key in sorted(fresh, key=lambda name: 0 if name in ("default_language", "locales") else 1):
        merged[key] = clean(key, fresh[key], merged)
    # ほかの必須の質問が未回答でも files() を組み立てられるよう仮の値を置く。仮の値は保存しない（fresh にない項目は足さない）。
    if merged.get("default_language", PENDING) == PENDING:
        merged["default_language"] = "ja"
    for key in required(merged):
        if merged.get(key, PENDING) == PENDING and FIELDS[key]["options"]:
            merged[key] = next(option["value"] for option in FIELDS[key]["options"] if option["value"] != PENDING)
    _, built, _ = files(merged)
    added = []
    for platform, target in built["targets"].items():
        current = updated["targets"][platform]
        for key, value in target.items():
            if key in ("bundle", "build_method", "build_command", "store_id"):
                continue
            if key == "locales":
                # Each store's own codes, worked out by files(); only when the profile has none.
                if "locales" in fresh and not current.get("locales"):
                    current["locales"] = value
                    added.append(f"{platform}.locales")
                continue
            if key == "declarations":
                for name, answer in value.items():
                    if name in fresh and name not in current.setdefault("declarations", {}):
                        current["declarations"][name] = answer
                        added.append(f"{platform}.declarations.{name}")
            elif is_open(key, current.get(key)) and _source_key(key) in fresh:
                current[key] = value
                added.append(f"{platform}.{key}")
    return updated, added, kept


def _source_key(target_key):
    for name, question_key in {**RENAMED, **LISTS}.items():
        if target_key == name:
            return question_key
    if target_key in ("default_language",):
        return "default_language"
    return target_key
