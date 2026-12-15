"""Which contact email each store screen asks for, who can see it, and which address policy the person chose.

Contact addresses are personal data. `start` keeps only the policy (an app-specific address, one shared desk, a personal
address, or undecided) and whether the address exists yet. The address itself is never asked for, stored, returned or
logged: the person gives it to the agent at the moment of the store step, in the chat, and the agent types it into the
store screen. Facts about each screen come from data/store-contacts.json, each tied to the operator's page and the day it
was read; an entry that was not read states nothing."""
import json
from pathlib import Path

import privacy_text

DATA = Path(__file__).resolve().parent.parent / "data" / "store-contacts.json"

POLICIES = (("app", "アプリ専用のアドレス（support-<アプリ名>@<自分のドメイン> のような形。自分の命名ルールがあればそれに従う）"),
            ("shared", "全アプリ共通の総合窓口のアドレス"),
            ("personal", "個人のアドレス（ストアに表示される欄では公開情報になります）"))
PRIVATE_POLICIES = (("same", "公開用と同じ"), *POLICIES)
READY = (("ready", "作成済みで、受信できる"), ("to_create", "まだ作っていない（作成手順と期限を案内する）"))
POLICY_KEYS = {key for key, _ in POLICIES} | {"pending"}
PRIVATE_KEYS = {key for key, _ in PRIVATE_POLICIES} | {"pending"}
READY_KEYS = {key for key, _ in READY} | {"pending"}
HINT = ("メールアドレスはここに入力しません（保存もしません）。どの種類のアドレスを使うかと、作成済みかだけを記録します。"
        "アドレスは、ストア画面に入力する直前に、あなたから受け取ります。")
PUBLIC_HINT = ("ストアの画面に表示される欄に使うアドレスです（Google Playのサポートメールと開発者プロフィール、Appleのサポートページ）。"
               "公開されるので、個人のアドレスは勧めません。")
PRIVATE_HINT = ("審査機関・ストアにだけ渡るアドレスです（Playのレーティング質問票のIARC連絡先、App Reviewの連絡先、開発者アカウントの連絡先）。"
                "「公開用と同じ」でも構いません。")
ADDRESS_ERROR = "メールアドレスは入力しないでください（保存もしません）。表示された選択肢から選んでください。"

# contact key -> (family, title, who sees it, where it is typed, when it is needed)
KINDS = {
    "play_developer_account": ("android", "Play開発者アカウントの連絡先", "private",
                               "Play Consoleの開発者アカウントを作る画面", "開発者アカウントを作る時"),
    "play_developer_public": ("android", "Play開発者プロフィールの公開メール", "public",
                              "開発者アカウントの公開プロフィール（個人はメールだけ、組織は電話も表示）", "開発者アカウントを作る時"),
    "play_support": ("android", "Playの掲載のサポートメール", "public",
                     "Play Console の Store settings > Store listing contact details", "ストアの掲載を保存する前。遅くとも製品版を審査に出す前"),
    "play_content_rating": ("android", "Playのコンテンツのレーティング質問票の連絡先", "private",
                            "Play Console のコンテンツのレーティング質問票（IARCとの連絡に使われる）",
                            "質問票に答える前（製品版に出すまでに必要。内部テストで必要かは未確認）"),
    "apple_support": ("apple", "Appleのサポートページの連絡先", "public",
                      "メールは入力せず、Support URLの先のサポートページに書く", "サポートページを公開し、Support URLを入力する前"),
    "apple_review": ("apple", "App Reviewの連絡先（氏名・メール・電話）", "private",
                     "App Store Connect の App Review 情報", "審査に提出する前"),
}
AUDIENCE = {"public": "ストアに表示される", "private": "審査機関・ストアにだけ渡る"}
FACT_IDS = {
    "play_developer_account": "GOOGLE-PLAY-DEVELOPER-ACCOUNT-CONTACT", "play_developer_public": "GOOGLE-PLAY-DEVELOPER-PUBLIC-PROFILE",
    "play_support": "GOOGLE-PLAY-STORE-SUPPORT-EMAIL", "play_content_rating": "GOOGLE-PLAY-CONTENT-RATING-EMAIL",
    "apple_support": "APPLE-SUPPORT-URL-CONTACT", "apple_review": "APPLE-APP-REVIEW-CONTACT",
}
WORKSPACE_FACT = "GOOGLE-WORKSPACE-ALIAS-STEPS"
WHEN_CREATE = ("アドレスを作るのは、ストア画面に入力する前です。最も早いのは開発者アカウントの作成時、遅くともレーティング質問票・"
               "ストア掲載（Store settings）・サポートページの公開の前、審査への提出前です。")


def contact_facts(path=DATA):
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))["contact_facts"]
        return {entry["id"]: entry for entry in entries}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def fact_row(fact_id, facts=None):
    """One fact for the person: the text with the page and the day it was read, or an honest 'unverified'."""
    entry = (facts if facts is not None else contact_facts()).get(fact_id)
    if not entry or entry.get("status") != "verified":
        return {"state": "unverified", "source_url": (entry or {}).get("source_url", ""),
                "message": "この画面の連絡先の扱いは未確認です。公式ページで確認してください。"}
    return {"state": "verified", "source_url": entry["source_url"], "verified_on": entry["verified_on"], "message": entry["fact"]}


def kinds_for(values):
    chosen = [part for part in (values.get("platforms") or "").split(",") if part]
    families = {"android" if platform == "android" else "apple" for platform in chosen}
    return [key for key, item in KINDS.items() if not families or item[0] in families]


def pending(value):
    return value in (None, "", "pending")


def decision(values):
    """The policy per audience. A private policy of 'same' resolves to the public one."""
    public = values.get("contact_public")
    private = values.get("contact_private")
    resolved = public if private == "same" else private
    return {"public": "pending" if pending(public) else public,
            "private": "pending" if pending(resolved) else resolved,
            "ready": "pending" if pending(values.get("contact_ready")) else values["contact_ready"]}


def address_shape(app):
    """The shape of an app-specific address, with the domain left to the person. The local part is not personal data."""
    return f"support-{app or '<アプリ名>'}@<自分のドメイン>"


def policy_for(kind, chosen):
    return chosen["public"] if KINDS[kind][2] == "public" else chosen["private"]


def summary(values, app=None, facts=None):
    """Per store screen: who sees it, the policy that applies, when it is needed and the verified fact. No address."""
    chosen = decision(values)
    facts = facts if facts is not None else contact_facts()
    rows = []
    for key in kinds_for(values):
        family, title, audience, where, needed = KINDS[key]
        policy = policy_for(key, chosen)
        row = {"key": key, "title": title, "audience": audience, "audience_label": AUDIENCE[audience], "where": where,
               "needed_before": needed, "policy": policy, "fact": fact_row(FACT_IDS[key], facts)}
        rows.append(row)
    undecided = chosen["public"] == "pending" or chosen["private"] == "pending"
    return {"policy": chosen, "kinds": rows, "undecided": undecided,
            "address_shape": address_shape(app) if chosen["public"] == "app" or chosen["private"] == "app" else None,
            "create_steps": create_steps(chosen) if chosen["ready"] != "ready" and (
                {"app", "shared"} & {chosen["public"], chosen["private"]}) else []}


def create_steps(chosen=None):
    """How to make an address when there is none yet. Sign-in, two-step verification and passkeys stay with the person."""
    entry = contact_facts().get(WORKSPACE_FACT)
    steps = [
        {"who": "person", "text": "使うドメインのメール管理画面（例　Google Workspaceの管理コンソール）に、あなたがサインインする。"
                                  "サインイン・2段階認証・パスキーはあなたが行います"},
        {"who": "person", "text": "受信できる専用のアドレスを作る（既存のユーザーにエイリアスとして追加するなど）。"
                                  "メニューの名前と手順は、管理画面で確認してください"
                                  + ("（Launch Towerの資料では未確認: " + entry["source_url"] + "）" if entry and entry.get("status") != "verified" else "")},
        {"who": "person", "text": "作ったアドレスで受信できることを確かめる（テストメールを自分宛てに送る）"},
        {"who": "person", "text": "ストア画面に入力する直前に、使うアドレスをエージェントに伝える（ファイル・ログ・コミット・PRには書かない）"},
    ]
    return steps


def notes(values, app=None):
    """Messages for the chosen policy, where each store screen needs it, and what happens while it is undecided."""
    chosen = decision(values)
    result = []
    summary_ = summary(values, app)
    if chosen["public"] == "pending" or chosen["private"] == "pending":
        stops = [f"{row['title']}（{row['needed_before']}）" for row in summary_["kinds"]
                 if row["policy"] == "pending"]
        result.append("連絡先メールが未定です。" + HINT + "未定のままだと、次の画面で止まります: " + "、".join(stops) + "。")
    if chosen["public"] == "personal" or chosen["private"] == "personal":
        public_kinds = [row["title"] for row in summary_["kinds"] if row["audience"] == "public" and row["policy"] == "personal"]
        if public_kinds:
            result.append("個人のアドレスを、ストアに表示される欄（" + "、".join(public_kinds)
                          + "）に使うと、公開情報になります。アプリ専用または総合窓口のアドレスを勧めます。")
        else:
            result.append("個人のアドレスは審査機関・ストアにだけ渡りますが、IARCなどからの連絡も届きます。受信を確認できるアドレスにしてください。")
    if summary_["address_shape"]:
        result.append(f"アプリ専用のアドレスの形: {summary_['address_shape']}。自分の命名ルールがあればそれに従います。")
    if summary_["create_steps"]:
        result.append("アドレスがまだありません。" + WHEN_CREATE)
    return result


def check_text(text):
    """True when the text holds something that looks like an email address, also disguised (＠, %40, "at … dot").
    Used to refuse answers, never to store them."""
    return "email" in privacy_text.kinds(text)
