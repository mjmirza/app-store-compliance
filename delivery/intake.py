"""Questions and answers stored with a registered release."""
import hashlib
import json
import re

import play_account
from dependencies import foreground_service_types

PENDING = "pending"
WORLDWIDE = "worldwide"
WORLDWIDE_LABEL = "全世界"


def region_label(release):
    """The planned countries as the checklist shows them, or "" while none are set."""
    if release.get("region_scope") == WORLDWIDE:
        excluded = ", ".join(release.get("region_excludes") or [])
        return f"{WORLDWIDE_LABEL}（除外: {excluded}）" if excluded else WORLDWIDE_LABEL
    return ", ".join(release.get("regions") or [])


BASE = ("first", "price", "regions", "purchases", "publication")
DECLARATIONS = ("ads", "data", "age", "sensitive_content", "ugc", "ai", "account_creation", "rights", "encryption",
                "app_access", "support", "public_support",
                "data_types", "tracking", "regulated")
# Asked once in `start` and kept on the profile target, so a release starts with them answered.
APP_DECLARATIONS = ("data", "ads", "age", "sensitive_content", "ugc", "ai", "account_creation", "app_access", "rights",
                    "encryption", "data_types", "tracking", "regulated")
DISTRIBUTION = ("tester_group", "tester_roster", "delivery_method")
REUSABLE = {"price", "regions", "publication", "supported_devices", "support", "public_support", "delivery_method"}
DEVICE_KEYS = ("iphone", "ipad", "android_phone", "android_tablet", "mac")
OPTION_LABELS = {PENDING: "未定", "na": "該当なし"}
TEST_PRIMARY = ("first", "tester_group", "test_plan")


def question(key, title, hint, choices=(), group="conditions"):
    return {"key": key, "title": title, "hint": hint, "group": group,
            "options": [{"value": value, "label": label} for value, label in (*choices, (PENDING, "未定"))]
                       if choices else []}


YES_NO = (("yes", "あり"), ("no", "なし"))
NA = (("na", "該当なし"),)
DEVICE = (("available", "使える実機あり"), ("none", "端末なし"),
          ("simulator", "シミュレータのみ"), *NA)
SUPPORT = (("reply", "返信のみ・対応完了後30日以内に削除"),
           ("diagnostics", "返信・不具合調査に利用し、対応完了後30日以内に削除"),
           ("documented", "別の確定済み運用を既存の公開ポリシー／申告根拠で参照"), *NA)


AGES = (("children", "子どもを対象に含む"), ("general", "子どもを対象に指定しない"), ("adults", "成人向け"))
SENSITIVE_HINT = ("次のどれか1つでも当てはまれば「あり」: 暴力・武器、性的な内容、下品な表現、酒・たばこ・薬物、医療・治療の情報、健康の話題、"
                  "恐怖、成人向けのテーマ、賭け事・模擬の賭け事・懸賞・ルートボックス、制限のないWeb閲覧、SNS機能、メッセージ・チャット、"
                  "位置情報の共有、出会い、保護者による制限や年齢確認の機能。どれもなければ「なし」")


# Top-level data categories, read on 2026-12-08. Apple: https://developer.apple.com/app-store/app-privacy-details/
# Play uses its own names (https://support.google.com/googleplay/android-developer/answer/10787469); both are shown.
DATA_TYPES = {
    "contact_info": ("Contact Info", "Personal info"), "health": ("Health & Fitness", "Health and fitness"),
    "financial": ("Financial Info", "Financial info"), "location": ("Location", "Location"),
    "sensitive": ("Sensitive Info", "Personal info"), "contacts": ("Contacts", "Contacts"),
    "user_content": ("User Content", "Messages / Photos and videos / Audio files / Files and docs"),
    "calendar": ("Other Data", "Calendar"), "browsing": ("Browsing History", "Web browsing"),
    "search": ("Search History", "App activity"), "identifiers": ("Identifiers", "Device or other IDs"),
    "purchases": ("Purchases", "Financial info"), "usage": ("Usage Data", "App activity"),
    "diagnostics": ("Diagnostics", "App info and performance"), "surroundings": ("Surroundings", "画面の分類で確認"),
    "body": ("Body", "画面の分類で確認"), "other": ("Other Data", "画面の分類で確認"),
}
REGULATED = {"finance": "金融", "health": "健康・フィットネス", "medical": "医療・医療機器・人を対象とする研究",
             "vpn": "VPN（VpnService）", "government": "行政", "news": "ニュース・雑誌",
             "background_location": "バックグラウンドの位置情報", "foreground_service": "フォアグラウンドサービス", "none": "どれもない"}
# The words the Mac app shows beside each data type code, so a person picks from a list instead of typing codes.
# Wording is Launch Tower's own; the store category each code maps to is DATA_TYPES above.
DATA_TYPE_LABELS = {
    "contact_info": "連絡先（名前・メールアドレス・電話番号など）", "health": "健康・フィットネス",
    "financial": "お金の情報（支払い情報・収入など）", "location": "位置情報",
    "sensitive": "機微な情報（人種・信条・性的指向など）", "contacts": "端末の連絡先（アドレス帳）",
    "user_content": "利用者が作った内容（メッセージ・写真・音声・ファイルなど）", "calendar": "カレンダー",
    "browsing": "Webの閲覧履歴", "search": "アプリ内の検索履歴", "identifiers": "ID（ユーザーID・端末IDなど）",
    "purchases": "購入履歴", "usage": "使い方の記録（操作・利用状況）", "diagnostics": "不具合の記録（クラッシュ・動作の重さ）",
    "surroundings": "周りの空間（カメラで読み取る部屋など）", "body": "体の動き（手や顔の動きなど）", "other": "その他のデータ",
}
# Questions answered with a comma-separated list of the codes above.
CODE_LISTS = {"data_types": DATA_TYPES, "regulated": REGULATED}


def code_list(key, value):
    """The answer as canonical codes. "none" cannot be combined with anything else."""
    chosen = list(dict.fromkeys(part for part in re.split(r"[\s,、]+", value.lower()) if part))
    allowed = CODE_LISTS[key]
    if not chosen or set(chosen) - set(allowed) or "none" in chosen and len(chosen) > 1:
        raise ValueError(f"{key} は次の語をカンマ区切りで指定してください: {', '.join(allowed)}")
    return ",".join(code for code in allowed if code in chosen)


def data_labels(value, store):
    """Store category names for a saved data_types answer. store is 0 for Apple, 1 for Play."""
    names = [DATA_TYPES[code][store] for code in value.split(",") if code in DATA_TYPES]
    return "、".join(dict.fromkeys(names))


def declaration_questions():
    """The app-level declarations, shared by `start` and the per-release checklist so the wording and values stay one."""
    return {
        "ads": question("ads", "広告", "例　第三者広告の表示なし。自社の他アプリの宣伝も広告に含みます", YES_NO, "declarations"),
        "data": question("data", "データの扱い", "例　端末内に保存し、問い合わせ・SDKの通信も含めて確認",
                         (("local", "端末内のみ（外部との通信もしない）"), ("user_directed", "個人データは集めないが、利用者の操作で外部と通信する"),
                          ("transmitted", "端末外へ送るデータあり")), "declarations"),
        "data_types": question("data_types", "端末の外に送るデータの種類", "SDKが送る分も含め、次の語をカンマ区切りで: "
                               + ", ".join(f"{code}（{names[0]}）" for code, names in DATA_TYPES.items()),
                               group="declarations"),
        "tracking": question("tracking", "トラッキング", "集めたデータを他社のデータと結びつけて広告や広告測定に使う、またはデータブローカーに渡す",
                             YES_NO, "declarations"),
        "regulated": question("regulated", "追加の申告が必要な分野・機能", "当てはまる語をカンマ区切りで: "
                              + ", ".join(f"{code}（{label}）" for code, label in REGULATED.items()), group="declarations"),
        "age": question("age", "対象年齢", "例　成人向け。ストアの年齢レーティングの質問の答えと合っているかを確かめます", AGES, "declarations"),
        "sensitive_content": question("sensitive_content", "年齢制限の質問に当てはまる内容", SENSITIVE_HINT,
                                      (("none", "なし"), ("some", "あり")), "declarations"),
        "ugc": question("ugc", "ユーザーが投稿・共有する内容", "例　利用者が書いた文章や画像を、ほかの利用者が見られる", YES_NO, "declarations"),
        "ai": question("ai", "生成AIの機能", "例　文章や画像を生成する機能、外部のAIサービスへの送信", YES_NO, "declarations"),
        "account_creation": question("account_creation", "アプリ内でのアカウント作成",
                                     "作れる場合は、アプリ内の削除の導線と、削除を依頼できるWebページが必要です", YES_NO, "declarations"),
        "rights": question("rights", "掲載・配信するコンテンツの権利", "例　第三者の素材は配信許諾取得済み",
                           (("owned", "自作・権利保有"), ("licensed", "第三者の配信許諾取得済み"), *NA), "declarations"),
        "app_access": question("app_access", "審査での特別なアクセス", "例　ログイン不要。必要な場合は審査用の専用設定を参照",
                               (("required", "審査用アカウント・手順あり"), *NA), "declarations"),
        "encryption": question("encryption", "暗号化・輸出申告の判断", "例　既存の輸出コンプライアンス根拠を参照",
                               (("exempt", "非該当・免除の根拠あり"), ("declaration", "申告する根拠あり")), "declarations"),
    }


# App Store Connect API, AgeRatingDeclaration attributes and their types. Read on 2026-12-07 from
# https://developer.apple.com/documentation/appstoreconnectapi/ageratingdeclaration (its JSON form). kidsAgeBand, the
# overrides, the Korea number and the info URL are left out: they are not "nothing applies" answers.
APPLE_AGE_LEVELS = ("alcoholTobaccoOrDrugUseOrReferences", "contests", "gamblingSimulated", "gunsOrOtherWeapons",
                    "medicalOrTreatmentInformation", "profanityOrCrudeHumor", "sexualContentGraphicAndNudity",
                    "sexualContentOrNudity", "horrorOrFearThemes", "matureOrSuggestiveThemes", "violenceCartoonOrFantasy",
                    "violenceRealisticProlongedGraphicOrSadistic", "violenceRealistic")
APPLE_AGE_FLAGS = ("gambling", "healthOrWellnessTopics", "lootBox", "messagingAndChat", "parentalControls", "ageAssurance",
                   "socialMedia", "socialMediaAgeRestricted", "sharedLocation", "datingAndRelationships",
                   "unrestrictedWebAccess", "userGeneratedContent")


def apple_declarations(values):
    """Apple's questionnaire answers that follow from the declarations, and a reason for each one that does not.
    The age rating is derived only when nothing applies; anything else is the owner's to write in apple_declarations.json."""
    answers, reasons = {}, {}
    wanted = {key: values.get(key) or PENDING for key in ("sensitive_content", "ugc", "ads", "age")}
    if PENDING in wanted.values():
        reasons["age_rating"] = "年齢制限の判断に使う申告（対象年齢、広告、投稿、当てはまる内容）に未回答があります。"
    elif wanted["sensitive_content"] != "none" or wanted["ugc"] != "no" or wanted["age"] == "children":
        reasons["age_rating"] = ("年齢制限の質問に当てはまる内容、利用者の投稿、または子ども向けの指定があります。"
                                 "回答を apple_declarations.json の ageRating に書いてください。")
    else:
        answers["ageRating"] = {**dict.fromkeys(APPLE_AGE_LEVELS, "NONE"), **dict.fromkeys(APPLE_AGE_FLAGS, False),
                                "advertising": wanted["ads"] == "yes"}
    encryption = values.get("encryption") or PENDING
    if encryption == "exempt":
        answers["usesNonExemptEncryption"] = False
    elif encryption == "declaration":
        reasons["export_compliance"] = "非免除の暗号化を使う申告は、書類が必要です。App Store Connectの公式画面で申告してください。"
    else:
        reasons["export_compliance"] = "暗号化・輸出申告の判断が未回答です。"
    return answers, reasons


# Play Console screens that have no write API. Field names and menu paths were read from Play Console Help on 2026-12-07.
PLAY_HELP = "https://support.google.com/googleplay/android-developer/answer/"
APP_CONTENT = "Monitor and improve > Policy and programs > App content"


def play_console_script(values, release, privacy_urls, deletion_url, findings=()):
    """What to enter on each Play Console screen, taken from the saved answers. `enter` holds only what the answers
    settle; `decide` is what the person must still choose; `readback` is what to confirm on the screen after saving.
    `findings` are the dependency rows from delivery/dependencies.py; they add to `decide` and add the foreground
    service screen, and never fill a value in."""
    hits = {row["id"]: row for row in findings}

    def from_dependencies(screen_key):
        return [f"{row['label']}: {text}" for row in findings if screen_key in row["play_screens"] for text in row["needs"]]
    def known(key):
        value = values.get(key)
        return value if value and value != PENDING else None

    def screen(key, title, path, page, enter=(), decide=(), readback="保存した値が画面に表示されることを確認する"):
        return {"screen": key, "title": title, "path": path, "source": PLAY_HELP + page,
                "enter": [{"field": field, "value": value} for field, value in enter], "decide": list(decide),
                "readback": readback}

    restricted = play_account.screen_notes(play_account.assess(values.get("play_account"), known("regulated")))
    screens = [screen("privacy_policy", "プライバシーポリシー", APP_CONTENT + " > Privacy Policy", "9859455",
                      [("Privacy policy URL", url) for url in privacy_urls],
                      [] if privacy_urls else ["公開したプライバシーポリシーのURL（原稿の privacy_url.txt）"])]
    price = str(release.get("price") or "")
    if price and price.lower() != "free":
        screens.append(screen(
            "app_price", "アプリの価格", "Monetize with Play > Products > App pricing", "6334373", [("基準の価格", price)],
            ["入力する前に金額を本人に見せる。一度無料で提供したアプリは有料にできません"],
            "価格と国ごとの一覧を読み戻す"))
    ads = known("ads")
    screens.append(screen("ads", "広告", APP_CONTENT + " > Ads", "9859455",
                          [("Does your app contain ads", "Yes" if ads == "yes" else "No")] if ads else [],
                          [] if ads else ["広告の有無（申告「広告」が未回答）"]))
    access = known("app_access")
    screens.append(screen(
        "sign_in", "審査用のログイン", APP_CONTENT + " > Sign-in details", "15748846",
        [("制限", "ログインなどの制限がある。Add new instructions で手順を追加（最大5組・英語）")] if access == "required"
        else [("制限", "制限された機能はない")] if access == "na" else [],
        ["ユーザー名とパスワードは入力する直前に本人が渡す（保存しない）"] if access == "required"
        else [] if access else ["審査にログインが要るか（申告が未回答）"],
        "保存できたことだけを読み戻す。ユーザー名とパスワードは記録しない"))
    age = known("age")
    screens.append(screen(
        "target_audience", "対象年齢", APP_CONTENT + " > Target audience and content", "9867159",
        [("Target age", "18 and over")] if age == "adults" else [],
        ["年齢層を本人が選ぶ（5歳以下、6-8、9-12、13-15、16-17、18歳以上から複数可。子どもを含むと Families ポリシーが適用される）"]
        if age != "adults" else ["未成年の利用を制限する欄（Restrict Minor Access）を使うか"],
        "要約画面の年齢層が回答と一致することを確認する。先に広告、ログイン、プライバシーポリシーを保存しておく"))
    hints = [f"{title}: {label}" for title, label in (
        ("年齢制限の質問に当てはまる内容", {"none": "なし", "some": "あり"}.get(known("sensitive_content"))),
        ("利用者の投稿・共有", {"yes": "あり", "no": "なし"}.get(known("ugc"))),
        ("生成AI", {"yes": "あり", "no": "なし"}.get(known("ai")))) if label]
    screens.append(screen(
        "content_rating", "コンテンツのレーティング", APP_CONTENT + " > Content ratings > Start", "9859655",
        [("参考（質問票の回答の根拠）", hint) for hint in hints],
        ["連絡先メール（IARCとの連絡用。入力の直前に本人が渡す）", "カテゴリ", "質問票の各回答（画面の質問文を読んで本人と確認する）",
         *from_dependencies("content_rating")],
        "Summary の判定を本人に見せてから Submit する"))
    data = known("data")
    account = known("account_creation")
    safety = [("Data collection", {"local": "端末の外に送るデータはない", "user_directed": "アプリ自身は個人データを集めない。利用者の操作で外部と通信する（Data safetyの答えは本人が確認）", "transmitted": "端末の外に送るデータがある"}[data])] if data else []
    if account == "yes":
        safety.append(("Account deletion URL", deletion_url) if deletion_url else ("Account creation", "アプリ内でアカウントを作れる"))
    elif account == "no":
        safety.append(("Account creation", "アプリ内でアカウントを作れない"))
    if data == "transmitted" and known("data_types"):
        safety.append(("Data types", data_labels(values["data_types"], 1)))
    missing = [] if data else ["データを端末の外に送るか（申告が未回答）"]
    if not account:
        missing.append("アプリ内でアカウントを作れるか（申告が未回答）")
    if account == "yes" and not deletion_url:
        missing.append("アカウント削除を依頼できるWebページのURL（原稿フォルダの account_deletion_url.txt）")
    screens.append(screen(
        "data_safety", "データセーフティとアカウント削除", APP_CONTENT + " > Data safety", "13327111", safety,
        missing + ["データの種類と用途（CSVを `data-safety <ID>` で送るか、画面で入力する）", *from_dependencies("data_safety")],
        "Data safety の要約と提出状態を確認する"))
    if "FOREGROUND-SERVICE" in hits or known("regulated") and "foreground_service" in known("regulated").split(","):
        types = foreground_service_types(findings)
        screens.append(screen(
            "foreground_service", "フォアグラウンドサービスの申告", APP_CONTENT + " > Foreground service permissions",
            "13392821", [("申告する種類", name) for name in types],
            ["種類ごとの機能の説明（アプリの動作に合わせて本人が書く）",
             "タスクが後回しにされた・中断されたときの利用者への影響", "機能を操作する手順を見せる動画のリンク（本人が用意）",
             "使う種類（マニフェストの権限から読み取れない場合）" if not types else "種類が実装と合っているか"],
            "種類ごとの説明、影響、動画リンクが保存され、申告の状態が完了になることを確認する。審査の対象になる"))
    for key, title, path, page, decide in (
            ("financial_features", "金融機能の申告", "Financial features", "13849271", "金融の機能があるか（なくても「なし」を申告する）"),
            ("health", "健康アプリの申告", "Health apps", "14738291", "健康の機能があるか（なくても「なし」を申告する）"),
            ("government", "行政アプリの申告", "Government apps", "9514050", "政府・行政機関のアプリか")):
        topic = "finance" if key == "financial_features" else key
        chosen = (known("regulated") or "").split(",")
        enter = ([("申告の回答", "該当する" if topic in chosen or topic == "health" and "medical" in chosen else "該当しない")]
                 if known("regulated") else ())
        item = screen(key, title, APP_CONTENT + " > " + path, page, enter,
                      [decide, "ニュース・雑誌のアプリなら News and magazine apps も申告する"] if key == "government" else [decide],
                      "申告の状態が完了になることを確認する")
        if (note := restricted.get(key)) and note["state"] != "ok":
            item["account_restriction"] = note
            item["decide"].insert(0, ("【停止】" if note["state"] == "blocked" else "【要確認】") + note["message"])
        screens.append(item)
    screens.append(screen(
        "category", "カテゴリとタグ", "Grow users > Store presence > Store settings > App category", "9859673", (),
        ["アプリかゲームか、カテゴリ（Appleのカテゴリとは別の一覧）", "タグ（任意、最大5つ）"]))
    regions = region_label(release)
    if release.get("track") != "internal":
        path = ("Test and release > Production" if release.get("track", "production") == "production"
                else "Test and release > Testing > " + ("Open testing" if release["track"] in ("open", "beta")
                                                        else "Closed testing > Manage track")) + " > Countries / regions"
        screens.append(screen(
            "countries", "配信する国と地域", path, "7550024",
            [("Add countries / regions", regions)] if regions else [], [] if regions else ["配信する国と地域"],
            "選んだ国の数と一覧が回答と一致することを確認する（内部テストには適用されない）"))
    return screens


def questions(release):
    platform = release["platform"]
    production = release["track"] == "production"
    testing = platform == "ios" or platform == "android" and not production
    yield question("first", "初回か更新か", "例　このストアでの初回公開", (("yes", "初回"), ("no", "更新")))
    yield question("account_setup", "本人によるストアの初期設定", "例　初回の規約・宣誓が表示されている",
                   (("ready", "済み"), ("sign_in", "サインインが必要"), ("agreement", "規約・宣誓の確認が必要"),
                    ("identity", "本人確認が必要"), *NA))
    if production:
        yield question("price", "価格", "例　無料は free、有料は JPY 400")
        yield question("regions", "配信地域", "例　全世界、日本のみは JP、複数の場合は JP, US")
        yield question("purchases", "アプリ内課金・支援購入", "例　このビルドでは支援購入を提供しない", YES_NO)
        yield question("publication", "本番の公開方法", "例　審査通過後に本人が公開", (("manual", "手動"), ("automatic", "自動")))
        pairs = {
            "ios": (("phone", "iPhone"), ("tablet", "iPad"), ("both", "iPhone・iPad")),
            "android": (("phone", "スマートフォン"), ("tablet", "タブレット"), ("both", "スマートフォン・タブレット")),
            "macos": (("mac", "Mac"),),
        }
        yield question("supported_devices", "掲載・配信の対象端末", "例　iPhone・iPadの両方に対応", pairs[platform])
        asked = declaration_questions()
        for key in ("ads", "data", "data_types", "tracking", "regulated", "age", "sensitive_content", "ugc", "ai", "account_creation"):
            yield asked[key]
        yield question("support", "問い合わせ・診断データの運用", "例　問い合わせへの返信と不具合調査に使い、対応完了後30日以内に削除", SUPPORT, "declarations")
        yield question("public_support", "公開する問い合わせ窓口", "例　いま公開しているメールまたはサポートURLを、アプリの設定から使う",
                       (("configured", "公開用の窓口は確定済み"), *NA), "declarations")
        yield asked["rights"]
        yield asked["app_access"]
    if platform != "android":
        yield declaration_questions()["encryption"]
    if testing:
        groups = (("self", "自分の端末のみ"), ("invited", "指名済みテスター"), ("closed", "製品版アクセス条件のあるクローズドテスト"))
        if platform == "ios":
            groups = groups[:2]
        yield question("tester_group", "テストする人", "例　指名済みのテスターだけに案内", (*groups, *NA), "testing")
        yield question("tester_roster", "テスターの確定状況", "指名済み・クローズドテストの場合は、いまある宛先リストと合っているかを確かめます",
                       (("confirmed", "対象のアカウントを確かめた"), *NA), "testing")
        yield question("delivery_method", "参加リンクの届け方", "例　確認済みテスター宛てのメールに参加リンクとビルド番号を記載",
                       (("email", "確認済み宛先へメール"), ("direct", "端末で開ける既存の連絡経路"), *NA), "testing")
        yield question("test_plan", "実機QAの端末と操作", "例　Android QA: PDFを開く, 再起動後に表示（1端末につき1行）",
                       group="devices")
    devices = {"ios": (("iphone", "iPhone"), ("ipad", "iPad")),
               "android": (("android_phone", "Androidスマートフォン"), ("android_tablet", "Androidタブレット")),
               "macos": (("mac", "Mac"),)}
    for key, label in devices[platform]:
        yield question(key, label + "の実機", "例　端末なし。画面・基本操作のみシミュレータで確認", DEVICE, "devices")


def identity(target):
    keys = ("bundle", "store_id", "provider")
    console_ids = ("play_console_developer_id", "play_console_app_id")
    return {**{key: target.get(key) for key in keys}, **{key: target[key] for key in console_ids if key in target}}


def registration_matches(release, target):
    return release.get("registration_identity", identity(target)) == identity(target)


def plan_text(plan):
    return "\n".join(f"{device}: {', '.join(operations)}" for device, operations in sorted(plan.items()))


def prefill(release, target):
    current = release.get("intake", {})
    if not registration_matches(release, target):
        return {}, {}
    valid_scope = current.get("identity") == identity(target)
    values = current.get("answers", {}).copy() if valid_scope else {}
    for key in ("first", "purchases"):
        value = release.get(key)
        if type(value) is bool:
            values[key] = "yes" if value else "no"
    for key in ("price", "publication"):
        if release.get(key):
            values[key] = release[key]
    if region_label(release):
        values["regions"] = region_label(release)
    if release.get("test_plan"):
        values["test_plan"] = plan_text(release["test_plan"])
    # What `start` already asked for the app. An answer saved with this release wins.
    for key, value in (target.get("declarations") or {}).items():
        values.setdefault(key, value)
    return values, current if valid_scope else {}


def checklist(release, target):
    values, saved = prefill(release, target)
    fields = []
    primary = BASE if release["track"] == "production" else TEST_PRIMARY
    for item in questions(release):
        key = item["key"]
        if key in ("data_types", "tracking") and values.get("data") in ("local", "user_directed"):
            continue
        value = values.get(key, "")
        if saved and value != saved["submitted"].get(key, ""):
            state = "changed"
        elif not value:
            state = "missing"
        elif value == PENDING:
            state = "undecided"
        else:
            state = "saved" if saved else "prefilled"
        # 先に表示するのは次の作業に必要な質問と、見直しが必要な回答。
        field = {**item, "value": value, "state": state, "primary": key in primary or state == "changed"}
        if state == "changed":
            field["previous"] = saved["submitted"].get(key, "")
        if reused := saved.get("reused_from", {}).get(key):
            field["reused_from"] = reused
        fields.append(field)
    inputs = [identity(target), saved, values]
    if release.get("region_scope") == WORLDWIDE:
        inputs.append(release.get("regions", []))
    if release.get("region_excludes"):
        inputs.append(release["region_excludes"])
    revision = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    return {"id": release["id"], "saved_at": saved.get("saved_at"), "fields": fields, "revision": revision}


def parse_plan(value):
    plan = {}
    for line in value.splitlines():
        device, separator, operations = line.partition(":")
        device = device.strip()
        names = [operation.strip() for operation in operations.split(",")]
        if (not separator or not device or device in plan or any(not name for name in names)
                or len(names) != len(set(names))):
            raise ValueError("実機QAは「端末の表示名: 操作, 操作」の形式で1端末ずつ入力してください。")
        plan[device] = names
    return plan


def save_answers(release, target, answers, timestamp):
    fields = {item["key"]: item for item in questions(release)}
    if not isinstance(answers, dict) or not answers or answers.keys() - fields.keys():
        raise ValueError("開始時の確認リストに表示された項目を指定してください。")
    values, previous = prefill(release, target)
    reused = previous.get("reused_from", {}).copy()
    for key, value in answers.items():
        if not isinstance(value, str) or len(value) > (2048 if key == "test_plan" else 180):
            raise ValueError("開始時の回答の形式を確認してください。")
        value = value.strip()
        if key == "regions" and value.lower() == WORLDWIDE:
            value = WORLDWIDE_LABEL
        if value == values.get(key):
            continue
        reused.pop(key, None)
        options = {item["value"] for item in fields[key]["options"]}
        if key == "test_plan" and value == "na":
            release.pop(key, None)
            values[key] = value
            continue
        if key in CODE_LISTS and value not in ("", PENDING):
            value = code_list(key, value)
        if value in ("", PENDING) and not options:
            value = value or PENDING
        elif options and value not in options and value:
            raise ValueError(f"{fields[key]['title']}の選択肢を確認してください。")
        if value == PENDING or not value:
            if key in (*BASE, "test_plan"):
                release.pop(key, None)
            if key == "regions":
                release.pop("region_scope", None)
                release.pop("region_excludes", None)
            values[key] = value
            continue
        if not options and (re.search(r"[@/]|\+\d|\d{2,}[- ]\d{2,}[- ]\d{3,}", value)
                            or any(not char.isprintable() and char != "\n" for char in value)):
            raise ValueError("開始時の確認リストには連絡先、URLや認証情報を入力しないでください。")
        if key in ("first", "purchases"):
            release[key] = value == "yes"
        elif key == "price":
            if value != "free" and not re.fullmatch(r"[A-Z]{3} [0-9]{1,8}(?:\.[0-9]{1,2})?", value):
                raise ValueError("価格は free または通貨コードと金額（例 JPY 400）で入力してください。")
            release[key] = value
        elif key == "regions":
            excluded = re.fullmatch(rf"{WORLDWIDE_LABEL}（除外: ([A-Z]{{2}}(?:, [A-Z]{{2}})*)）", value)
            release.pop("region_excludes", None)
            if excluded:
                release["region_scope"] = WORLDWIDE
                release["regions"] = []
                release["region_excludes"] = sorted(set(excluded[1].split(", ")))
            elif value == WORLDWIDE_LABEL:
                release["region_scope"] = WORLDWIDE
                release["regions"] = []
            else:
                regions = re.split(r"[\s,、]+", value.upper())
                if any(not re.fullmatch(r"[A-Z]{2}", region) for region in regions):
                    raise ValueError("全世界または二文字の地域コードで入力してください（例 JP, US）。")
                release.pop("region_scope", None)
                release["regions"] = sorted(set(regions))
                value = ", ".join(release["regions"])
        elif key == "publication":
            release[key] = value
        elif key == "test_plan":
            release[key] = parse_plan(value)
            value = plan_text(release[key])
        values[key] = value
    release["intake"] = {
        "identity": identity(target), "saved_at": timestamp, "reused_from": reused,
        "submitted": {key: values.get(key, "") for key in fields},
        "answers": {key: value for key, value in values.items()
                    if key in fields and (key not in (*BASE, "test_plan") or value in (PENDING, "na"))},
    }


def unresolved(report, keys):
    return [item["title"] for item in report["fields"]
            if item["key"] in keys and item["state"] in ("missing", "undecided", "changed")]


def open_questions(report):
    fields = {item["key"]: item for item in report["fields"]}
    group = fields.get("tester_group", {}).get("value")
    inactive = {"tester_roster"} if group not in {"invited", "closed"} else set()
    if group == "na":
        inactive.add("delivery_method")
    return [field for key, field in fields.items() if key not in inactive and (
        field["state"] in {"missing", "undecided", "changed"} or key == "tester_roster" and field["value"] == "na")]


def summary_rows(report):
    rows = []
    for item in report["fields"]:
        labels = {option["value"]: option["label"] for option in item["options"]}
        value = item["value"]
        display = labels.get(value, OPTION_LABELS.get(value, value)) or "未記入"
        if item["state"] == "changed":
            display += f"（変更前 {labels.get(item['previous'], item['previous']) or '未記入'}）"
        rows.append((item["title"], display))
    return rows
