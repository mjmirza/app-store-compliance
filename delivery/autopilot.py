"""`go`: from an app folder to the store with one sheet of answers.

`start` asks in rounds. `go` puts what the folder and earlier apps show, and the questions only the person can answer, on
one sheet; one reply registers the app. After that it runs the local work and divides what is left between the agent,
the person, the stores and the testers. Nothing here writes a file, opens the network or decides an answer: a declaration
is either asked, or recommended with the place in the source it was read from."""
import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil

import build_settings
import dependencies
import existing_listing
from intake import PENDING, declaration_questions, question, SUPPORT
from journey import ASKED
import pages
import start as guide

# One question instead of seven: (key, the answer when it applies, the answer when it does not). The person sees the
# whole text of every item, so "none" is an answer to each of them.
FEATURES = (("ads", "yes", "no"), ("purchases", "yes", "no"), ("ugc", "yes", "no"), ("ai", "yes", "no"),
            ("account_creation", "yes", "no"), ("app_access", "required", "na"), ("sensitive_content", "some", "none"))
APPLIES = "features"
# Answers about the account or the person, the same for every app of theirs.
ACCOUNT_KEYS = ("default_language", "play_account", "copyright_holder", "contact_public", "contact_private", "contact_ready",
                "pages_connect", "tester_plan", "tester_count")
DEVICES = {"ios": (("phone", "iPhone"), ("tablet", "iPad"), ("both", "iPhone・iPad")),
           "android": (("phone", "スマートフォン"), ("tablet", "タブレット"), ("both", "スマートフォン・タブレット"))}
# Answers kept with the production release (intake), not with the app.
EXTRA = {**{f"{platform}_devices": question(f"{platform}_devices", f"対象端末（{'iOS' if platform == 'ios' else 'Android'}）",
                                            "掲載・配信の対象にする端末。タブレットを含めるなら、その画面の画像も要ります", choices)
            for platform, choices in DEVICES.items()},
         "support": question("support", "問い合わせ・診断データの運用", "利用者からの問い合わせと不具合の記録を、どう使いいつ消すか", SUPPORT)}
DEFAULT = "Launch Towerの既定"
# Values that follow from an answer on the sheet, with the rule the sheet states. They are saved with that answer; any
# other value worked out after a change is shown again before the app is registered.
FOLLOWS = {
    "locales": "掲載する言語を書かなければ、既定の言語だけにします",
    "package_name": "Androidのパッケージ名を書かなければ、Bundle IDと同じにします",
    "contact_private": "審査用の連絡先を書かなければ、公開用と同じにします",
    "contact_ready": "連絡先をアプリ専用にした場合は、アプリのポリシー文書に宛先が書かれていれば用意済み、なければまだ作っていないものとして進めます",
    "listing_languages": "掲載文の下書きの言語は、掲載する言語に合わせます",
    "tester_emails": "テスターのアドレスは、ストア画面に入れる直前に受け取ります",
    "pages_connect": "GitHubとのつなぎ方は、つながっていなければページを公開するときに決めます",
    "pages_status": "ポリシーのページは、すでにあるURLを使う場合だけ公開済みとして進めます",
}
# The order the questions are shown in: what cannot be changed later first.
PRICE_FIRST = ("platforms", "name", "bundle", "package_name", "default_language", "locales", "price_type", "base_territory", "base_price",
               APPLIES, "products")


def draft_id(repo):
    return "go:" + hashlib.sha256(str(repo).encode()).hexdigest()[:16]


def account_answers(profiles, releases):
    """What the person already answered about themselves, when every registered app agrees: {key: (value, app name)}."""
    seen = {}
    for profile in profiles:
        saved = guide._saved_answers(profile)
        if play := profile["targets"].get("android", {}).get("play_account"):
            saved["play_account"] = play
        if any(platform != "android" and target.get("store_id") for platform, target in profile["targets"].items()):
            saved["apple_account"] = "have"
        # An address made for one app says nothing about the next one.
        if "app" in (saved.get("contact_public"), saved.get("contact_private")):
            saved.pop("contact_ready", None)
        for key in (*ACCOUNT_KEYS, "apple_account"):
            if saved.get(key) not in (None, PENDING, "none", "na"):
                seen.setdefault(key, []).append((saved[key], profile["name"]))
    names = {profile["id"]: profile["name"] for profile in profiles}
    for release in releases:
        value = release.get("intake", {}).get("answers", {}).get("support")
        if value not in (None, "", PENDING) and release["app"] in names:
            seen.setdefault("support", []).append((value, names[release["app"]]))
    return {key: rows[0] for key, rows in seen.items() if len({value for value, _ in rows}) == 1}


def device_support(repo, platforms):
    """{platform: code} for what the project says it runs on. Left out when the project does not say one thing."""
    found = {}
    tree = guide.repo_hints.Folder(repo)
    if "ios" in platforms:
        rows = guide.repo_hints.matches(tree, re.compile(r"TARGETED_DEVICE_FAMILY = \"?([0-9,]+)\"?;"), *guide.repo_hints.xcproj.PROJECT_FILES)
        codes = {value for value, _ in rows}
        if len(codes) == 1 and (code := {"1": "phone", "2": "tablet", "1,2": "both"}.get(codes.pop())):
            found["ios"] = (code, sorted({place for _, place in rows})[:3])
    return found


def recommended(draft, known):
    """(working draft with every recommended answer on it, the rows to show). Each value passed the same check as a typed
    answer. An answer the person already gave is never replaced."""
    values = dict(draft["answers"])
    repo = values["repo"]
    rows = []

    def put(key, value, evidence):
        if values.get(key, PENDING) != PENDING or key not in guide.FIELDS or not guide.applies(guide.FIELDS[key], values):
            return
        try:
            values[key] = guide.clean(key, value, values)
        except ValueError:
            return
        rows.append({"key": key, "title": guide.FIELDS[key]["title"], "value": values[key],
                     "label": guide.label_of(key, values[key]), "evidence": evidence})

    for row in guide.proposal({"answers": values}):
        put(row["key"], row["value"], row["evidence"])
    if "default_language" in known:
        put("default_language", known["default_language"][0], [f"登録済みの「{known['default_language'][1]}」と同じ"])
    if values.get("default_language", PENDING) != PENDING:
        put("locales", values["default_language"], [DEFAULT + "（既定の言語だけ）"])
    put("app_type", "app", [DEFAULT + "（後から変更できます）"])
    if values.get("bundle", PENDING) != PENDING:
        put("sku", values["bundle"], [DEFAULT + "（Bundle IDと同じ）"])
    for key in (*ACCOUNT_KEYS, "apple_account"):
        if key in known:
            put(key, known[key][0], [f"登録済みの「{known[key][1]}」と同じ"])
    if build_settings.distribution_team():
        put("apple_account", "have", ["このMacにApp Store配布用の証明書（Apple Distribution）があります。加入者だけが作れます"])
    if shutil.which("xcodebuild"):
        put("mac", "yes", ["このMacに xcodebuild があります"])
    put("pages_status", "live" if values.get("pages_place") == "existing" else "planned", [DEFAULT])
    if pages.remote_slug(repo):
        put("pages_connect", "existing_auth", ["このフォルダはGitHubとつながっています"])
    put("pages_connect", "later", [DEFAULT + "（ページを公開するときに決めます）"])
    if values.get("contact_public") == "app":
        if policy := existing_listing.policy_with_contact(repo):
            put("contact_ready", "ready", [f"{policy} に宛先が書かれています"])
        put("contact_ready", "to_create", [DEFAULT + "（アプリごとに作るため）"])
    put("contact_private", "same", [DEFAULT])
    put("listing_copy", "draft", [DEFAULT + "（下書きはエージェントが作ります）"])
    languages = {code.split("-")[0] for code in values.get("locales", "ja").split(",")}
    put("listing_languages", "ja_en" if {"ja", "en"} <= languages else "ja", [DEFAULT + "（掲載する言語から）"])
    put("listing_tone", "none", [DEFAULT])
    # A personal Play account needs testers for its closed test, so "only me" is not assumed there.
    if "android" not in guide.platforms_of(values) or values.get("play_account") == "organization":
        put("tester_plan", "self", [DEFAULT])
    put("tester_emails", "later", [DEFAULT + "（ストア画面に入れる直前に受け取ります）"])
    return {**draft, "answers": values}, rows


def source_signs(repo):
    """{declaration: places in the source that suggest it applies}."""
    signs = {}
    for row in guide.suggestions(repo):
        signs.setdefault(row["key"], []).extend(row["evidence"])
    for row in dependencies.scan(repo):
        for key in row["answers"]:
            signs.setdefault(key, []).extend(f"{row['label']}: {place}" for place in row["evidence"][:2])
    return signs


def ask_list(values, signs):
    """The questions still open once the recommended answers are taken. `values` holds them."""
    items, group = [], []
    for key, _, _ in FEATURES:
        if key not in values and key not in signs:
            group.append(key)
    if len(group) > 1:
        texts = {**declaration_questions(), "purchases": guide.FIELDS["purchases"]}
        items.append({"key": APPLIES, "title": "このアプリに当てはまるもの（複数可）", "multi": True, "exclusive": ["none"],
                      "hint": "当てはまるものをカンマ区切りで。1つもなければ none。書かなかった項目は「なし」と答えたことになります。",
                      "options": [{"value": key, "label": texts[key]["title"], "hint": texts[key]["hint"]} for key in group]
                      + [{"value": "none", "label": "どれも当てはまらない"}]})
    else:
        group = []
    for _, _, fields in guide.ROUNDS:
        for field in fields:
            key = field["key"]
            if key in group or key in ("bundle_confirm", "locales") or not guide.unanswered(field, values):
                continue
            row = plain(field)
            if signs.get(key):
                row["evidence"] = list(dict.fromkeys(signs[key]))[:3]
            items.append(row)
    order = {key: number for number, key in enumerate(PRICE_FIRST)}
    return sorted(items, key=lambda item: order.get(item["key"], len(order)))


def plain(field):
    """A question as the sheet shows it. There is no "undecided": an app is registered with its answers or not yet."""
    return {**{name: field[name] for name in ("key", "title", "hint", "multi", "exclusive") if field.get(name)},
            "options": [option for option in field["options"] or field.get("choices") or [] if option["value"] != PENDING]}


def followups(values, items):
    """Questions that only apply to some answers on this sheet, so they can be answered in the same reply."""
    asked = {item["key"] for item in items} | {option["value"] for item in items if item["key"] == APPLIES
                                               for option in item["options"]}
    rows = []
    for _, _, fields in guide.ROUNDS:
        for field in fields:
            when = field.get("when")
            if not when or when["key"] not in asked or field["key"] in values or field["key"] in FOLLOWS and field["key"] != "contact_ready":
                continue
            options = [option["value"] for option in guide.FIELDS[when["key"]]["options"] if option["value"] != PENDING]
            answers = when.get("in") or ([when["is"]] if "is" in when else [value for value in options if value != when["not"]])
            if field["key"] == "contact_ready":
                answers = ["shared", "personal"]
            rows.append({**plain(field), "when": {when["key"]: answers}})
    return rows


def spread(answers, group):
    """Turn the one `features` answer into the declarations it stands for."""
    given = dict(answers)
    if APPLIES not in given:
        return given
    chosen = given.pop(APPLIES)
    chosen = {part.strip() for part in chosen.split(",") if part.strip()} if isinstance(chosen, str) else set()
    if not chosen or chosen - {*group, "none"} or "none" in chosen and len(chosen) > 1:
        raise ValueError(f"{APPLIES} は、{', '.join(group)} から当てはまるものか、none だけを指定してください。")
    for key, yes, no in FEATURES:
        if key in group:
            given.setdefault(key, yes if key in chosen else no)
    return given


def sheet(draft, known):
    """Everything the person has to see before the app is registered, and the value that stands for having seen it."""
    working, rows = recommended(draft, known)
    values, extra = working["answers"], draft.get("extra", {})
    signs = source_signs(values["repo"])
    items = ask_list(values, signs)
    chosen = guide.platforms_of(values)
    devices = device_support(values["repo"], chosen)
    offered = {**{f"{platform}_devices": (code, places) for platform, (code, places) in devices.items()},
               **({"support": (known["support"][0], [f"登録済みの「{known['support'][1]}」と同じ"])} if "support" in known else {})}
    for key, item in EXTRA.items():
        if key in extra or key.endswith("_devices") and key.removesuffix("_devices") not in chosen:
            continue
        options = [option for option in item["options"] if option["value"] != PENDING]
        if key in offered:
            value, places = offered[key]
            rows.append({"key": key, "title": item["title"], "value": value, "evidence": places,
                         "label": next(option["label"] for option in options if option["value"] == value)})
        elif chosen:
            items.append({"key": key, "title": item["title"], "hint": item["hint"], "options": options})
    table = guide.confirmation(values) if values.get("platforms", PENDING) != PENDING else []
    shown = [[row["key"], row["value"]] for row in rows] + [[row["key"], row["value"]] for row in table]
    confirmation = hashlib.sha256(json.dumps([values["repo"], shown], ensure_ascii=False).encode()).hexdigest()[:12]
    return {"working": working, "recommended": rows, "ask": items, "fixed": table, "followups": followups(values, items),
            "follows": list(FOLLOWS.values()),
            "confirmation": confirmation, "group": next(([o["value"] for o in item["options"] if o["value"] != "none"]
                                                         for item in items if item["key"] == APPLIES), [])}


def accept(draft, page, answers):
    """The draft with the sheet's recommended answers and the person's own on top."""
    if not isinstance(answers, dict):
        raise ValueError("回答をJSONオブジェクトで指定してください。")
    given = spread(answers, page["group"])
    extra = dict(draft.get("extra", {}))
    taken = {row["key"]: row["value"] for row in page["recommended"]}
    for source in (taken, given):
        for key in EXTRA.keys() & source.keys():
            value = source.pop(key)
            if value not in {option["value"] for option in EXTRA[key]["options"]} - {PENDING}:
                raise ValueError(f"{EXTRA[key]['title']}の選択肢を確認してください。")
            extra[key] = value
    if "repo" in given or "bundle_confirm" in given:
        raise ValueError("アプリのフォルダと確認表の確定は、回答に含めません（フォルダは引数、確定は --accept で指定します）。")
    if pending := [key for key, value in given.items() if value == PENDING]:
        raise ValueError(f"未定のままでは登録できません: {', '.join(sorted(pending))}")
    # An answer that replaces a recommended one can make others wrong (another store, another ID): those are worked out again.
    base = {key: value for key, value in taken.items() if key not in given}
    result = guide.update(draft, given) if given else dict(draft)
    if set(given) & {"platforms", "bundle", "default_language", "locales", "pages_place", "contact_public", "play_account"}:
        changed = {key for key, value in given.items() if taken.get(key) not in (None, value)}
        derived = {"platforms": set(base), "bundle": {"sku", "package_name"}, "default_language": {"locales", "listing_languages"},
                   "locales": {"listing_languages"}, "pages_place": {"pages_status", "pages_connect"},
                   "contact_public": {"contact_private", "contact_ready"}, "play_account": {"tester_plan", "tester_emails"}}
        for key in changed & derived.keys():
            base = {name: value for name, value in base.items() if name not in derived[key]}
    merged = {key: value for key, value in base.items()
              if guide.applies(guide.FIELDS[key], {**result["answers"], **base})}
    if merged:
        result = guide.update(result, merged)
    # What follows from these answers by a rule the sheet stated. Anything else that is new waits for the next sheet.
    for row in recommended({**result, "id": draft["id"]}, {})[1]:
        if row["key"] in FOLLOWS:
            result = guide.update(result, {row["key"]: row["value"]})
    return {**draft, **result, "id": draft["id"], "extra": extra}


# Who does a step. The engine calls the agent's own work "operator"; these are the ones that need the person.
PERSON_STEPS = {"mac_setup", "authentication", "testers", "approval", "account_setup", "device_mismatch"}
WHO = {"ai": "agent", "operator": "agent", "owner": "person", "tester": "person", "store": "store"}
LABELS = {"agent": "エージェントの作業", "person": "本人の作業", "store": "ストアの処理待ち"}
# What to run for the agent's steps, with {id} and {app} filled in, and how it ends. Steps not listed carry their own command or reason.
HOW = {
    "source": ("fix-plan {id}", "指摘を直し、直せないものは review-finding で根拠を残す。その後 go をやり直す"),
    "metadata": ("", "掲載文をアプリのREADME・ソース・既存資料だけから書き、表示された各フォルダ（folders）に保存する。go をやり直すと監査する"),
    "screenshots": ("device-capture", "シミュレータかエミュレータで実際の画面を撮り、screenshot-compose で仕上げ、device-capture import <ID> で取り込む。画像の見出しの文は本人に確かめる"),
    "artifact": ("resume {id} --run --build-missing", "署名済みの成果物を作る。止まった場合は表示された理由を先に直す"),
    "build_preflight": ("preflight {id}", "配布設定の指摘を直す"),
    "account": ("store-ids {app}", "ストアの画面でアプリの登録と契約・IDを照合し、attest <ID> account で記録する。アプリがまだなければ、確認表の値を本人に見せてから作る"),
    "declarations": ("suggest-answers {id}", "保存済みの申告をソースとストア画面に照らし、attest <ID> declarations で記録する。規約や宣誓への同意は本人が行う"),
    "checklist": ("", "docs/PRE-SUBMISSION-CHECKLIST.md を対象版で確かめ、attest <ID> checklist で記録する"),
    "storefront": ("", "ストアに保存された内容を読み戻し、attest <ID> storefront で記録する"),
    "listing_strength": ("", "挙がった欄を、アプリの実際の機能だけを根拠に書き直す（事実でないことは足さない）。提出前に直す。送信の承認のあとに変えると、承認は取り直しになる"),
    "public_pages": ("pages-draft {id} --out <フォルダ>", "ポリシーとサポートページの下書きを作り、本人が読んで承認してから公開する"),
    "review_feedback": ("", "App Store Connectの画面でApp Reviewのメッセージを読み、record-rejection <ID> --guideline <番号> で記録して直す。直したら "
                            "--fixed '直した内容' で記録し、go をやり直す。再提出には、この版の本人の承認が要る"),
    "managed_publishing": ("", "Play ConsoleのPublishing overviewで公開の管理がオンか読み、record-store-state <ID> managed_publishing --value on（または off）"
                               " --source <画面のURL> で記録する。オフなら、オンにしてよいかを本人に確かめる"),
    "distribution": ("", "ストア画面で対象トラックの配信を確かめ、record-test <ID> で記録する"),
}
# How a build that stopped at store signing begins its reason: certificates, profiles and the Apple sign-in are the person's.
UNSIGNED = "ストア用の署名ができません"
PERSON_HOW = {
    "artifact": "表示された証明書・プロファイル・サインインを、Xcodeか Apple Developer で用意する。パスワードや鍵はチャットに貼らない",
    "authentication": "ストアのAPIキーを、認証ランナー（例 op run）から環境変数で渡せるようにする。キーはチャットに貼らない",
    "device": "提出するビルドを実機で操作し、結果をエージェントに伝える",
    "contacts": "受信できる連絡先メールを用意する。アドレスは、ストア画面に入れる直前にだけ伝える",
    "approval": "確認票を読み、この版を審査に送信してよいかを答える",
}
# Decisions kept on the app; the step's work belongs to the agent once they are made.
DECIDED = {"listing_copy": "listing_copy", "public_pages": "public_pages"}
# The order the agent works in: what would make a later step start over comes first.
ORDER = ("mac_setup", "review_feedback", "source", "build_preflight", "metadata", "public_pages", "artifact", "screenshots", "account", "declarations",
         "checklist", "distribution", "storefront")
FINDING = re.compile(r"^\s*\[(CRITICAL|HIGH)\]\s+([A-Z][A-Z0-9.]*(?:-[A-Z0-9.]+)+)\s+(.*)$", re.M)


def short(code, reason):
    """The reason in one line. An audit's output is cut down to the findings that stop the release."""
    if code in ("source", "metadata", "build_preflight"):
        found = list(dict.fromkeys(f"{name} {text}".strip() for _, name, text in FINDING.findall(reason or "")))
        if found:
            return "；".join(found[:5]) + (f"；ほか{len(found) - 5}件" if len(found) > 5 else "")
    line = " ".join((reason or "").split())
    return line if len(line) <= 200 else line[:199] + "…"


def release_answers(extra, values, release):
    """What to save with a production release so its opening checklist is not asked again."""
    answers = {"support": extra.get("support"), "supported_devices": "mac" if release["platform"] == "macos"
               else extra.get(f"{release['platform']}_devices")}
    if values.get("contact_ready") == "ready":
        answers["public_support"] = "configured"
    return {key: value for key, value in answers.items() if value}


def who(step, target):
    code = step["code"]
    # Undecided is the person's; once decided, writing the text and the pages is the agent's work.
    if code in DECIDED:
        return "person" if target.get(DECIDED[code]) in (None, "", PENDING, "later", "undecided") else "agent"
    if code == "artifact" and UNSIGNED in (step["reason"] or ""):
        return "person"
    return "person" if code in PERSON_STEPS else WHO.get(step["owner"], "agent")


def handoff(rows, repo=None):
    """What is left over all versions, divided by who does it. `rows` is [(release, target, steps)]. The same step of two
    versions with the same reason is one entry with a command each. Steps that do not stop a submission are marked."""
    result, seen = {name: [] for name in LABELS}, {}
    for release, target, steps in rows:
        codes = {step["code"] for step in steps if step["state"] != "complete"}
        for step in steps:
            code = step["code"]
            side = who(step, target)
            # The draft is done when the listing audit passes, so it is not listed beside that audit.
            if step["state"] == "complete" or code == "listing_copy" and side == "agent" and "metadata" in codes:
                continue
            command, how = HOW.get(code, ("", "")) if side == "agent" else ("", PERSON_HOW.get(code, ""))
            if step.get("command"):
                command = " ".join(step["command"])
            command = command.replace("{id}", release["id"]).replace("{app}", release["app"])
            why = short(code, step["reason"])
            entry = seen.get((side, code, why))
            if entry is None:
                entry = seen[side, code, why] = {
                    "code": code, "title": step["title"], "why": why, "do": how or step["resume_when"], "releases": [], "commands": [],
                    "optional": code == "connected_devices"
                    or step.get("check_category") in ("additional_qa", "unverified_risk", "decision")}
                result[side].append(entry)
            entry["releases"].append(release["id"])
            if command and command not in entry["commands"]:
                entry["commands"].append(command)
            if side == "agent" and code == "screenshots" and release["platform"] != "android":
                # Pictures the app folder already has, with the command that shows the plan. Nothing is imported here.
                for place, locale in existing_listing.screenshot_folders(repo, target["locales"], release["platform"]) if repo else ():
                    entry["commands"].append(f"device-capture import {release['id']} --from {shlex.quote(str(place))} --locale {locale}")
                    entry["found"] = "アプリのフォルダに番号付きの画像があります。commands の import で、使える画像と理由を先に確かめられます（表示だけで、書き込みません）。"
            if code == "metadata" and release.get("metadata"):
                entry.setdefault("folders", []).append(release["metadata"])
    rank = {code: number for number, code in enumerate(ORDER)}
    for items in result.values():
        items.sort(key=lambda item: (item["optional"], rank.get(item["code"], rank["account"])))
    return result


# The store a release goes to, as a request names it.
STORE_OF = {"ios": "App Store（iOS）", "macos": "App Store（macOS）", "android": "Google Play"}
# The steps whose work is in a folder of the release, not in the app folder.
LISTED = {"metadata": "紹介文", "screenshots": "掲載画像"}
# The first line of a request: the work, and what to do with it. The Mac app shows this line under its own title for the
# step, so both use the same words (a test keeps them alike).
LEAD = {"source": ("ソースコードの指摘", "直して"), "build_preflight": ("配布設定の指摘", "直して"),
        "metadata": ("紹介文", "用意して"), "screenshots": ("掲載画像", "用意して")}
# What every request ends with: the actions that stay with the person, and what goes into no file and no chat.
REQUEST_RULES = ("ストアへの送信と公開、規約や申告への同意、IDの登録はしないでください。必要になったら、私に知らせてください。",
                 "パスワード・鍵・連絡先のアドレスは、ファイルにもこの会話にも書かないでください。",
                 "終わったら、変えたファイルと、残った指摘を短く知らせてください。")


def request(step, release, target, name, repo=None, workspace=None):
    """What the Mac app offers for a step it has no means for (journey.ASKED): {"text": what the person pastes into an AI
    assistant, "folder": where they do the work by hand}, or None. The text is the agent's part of `handoff` for this one
    step, with each command spelled out for this engine and this ledger. An audit that has not run is the app's own work,
    and a person who writes the listing gets no text. Nothing is read from the app folder, and nothing is saved."""
    code = step["code"]
    if code not in ASKED or step["state"] == "complete" or who(step, target) != "agent":
        return None
    if code != "screenshots" and step["state"] != "blocked":
        return None
    place = release.get({"metadata": "metadata", "screenshots": "pack"}[code]) if code in LISTED else repo
    found = {"folder": str(place)} if place and Path(place).is_dir() else {}
    if code == "metadata" and target.get("listing_copy") == "self":
        return found or None
    command, how = HOW[code]
    tool = "python3 " + shlex.quote(str(Path(__file__).resolve().with_name("launchtower.py")))
    if workspace:
        tool += " --workspace " + shlex.quote(str(workspace))
    command = command.replace("{id}", shlex.quote(release["id"])).replace("{app}", shlex.quote(release["app"]))
    store = STORE_OF.get(release["platform"], release["platform"])
    what, verb = LEAD[code]
    lines = [f"{name} の {store}向けの{what}を、Launch Tower の手順で{verb}ください。", "",
             f"バージョン: {release['version']}（ビルド {release['build']}）",
             f"対象の工程: {step['title']}", f"止まっている理由: {short(code, step['reason'])}", f"進め方: {how}"]
    if code == "metadata":
        tone = dict(guide.listing_copy.TONES).get(guide.listing_copy.decision(target)["tone"])
        if tone and tone != dict(guide.listing_copy.TONES)["none"]:
            lines.append(f"文体: {tone}")
        if target.get("locales"):
            lines.append("掲載する言語: " + "、".join(target["locales"]))
        lines.append("守る条件: " + "。".join(guide.listing_copy.RULES) + "。")
    lines += ["", f"Launch Tower でのID: {release['id']}"]
    if repo:
        lines.append(f"アプリのフォルダ: {repo}")
    if code in LISTED and found:
        lines.append(f"{LISTED[code]}のフォルダ: {found['folder']}")
    if command:
        # A command family with no argument lists its own commands.
        lines += ["", "使うコマンド:", f"{tool} {command if ' ' in command else command + ' --help'}"]
    lines += ["", "終わったら、次で点検をやり直してください（ビルドはしません）:", f"{tool} go {shlex.quote(release['app'])} --no-build",
              "", "決まり:"]
    lines += ["- " + rule for rule in REQUEST_RULES]
    return {**found, "text": "\n".join(lines)}


def outcome(left):
    """What happens next, in one sentence."""
    needed = {side: sum(not item["optional"] for item in items) for side, items in left.items()}
    if needed["agent"]:
        tail = f"本人の作業（{needed['person']}件）は、まとめて一度に頼んでください。" if needed["person"] else ""
        return f"エージェントの作業が{needed['agent']}件あります。上から進め、終わったら同じ go をやり直してください。" + tail
    if needed["person"]:
        return f"本人の作業が{needed['person']}件残っています。まとめて一度に頼んでください。"
    if needed["store"]:
        return "ストアの処理を待っています。状態が変わったら同じ go をやり直してください。"
    return "止まっている作業はありません。"


# The decisions the Mac app's simple view asks on its own screen (journey.DECIDED): the `start` questions that settle the
# step, the first of which is asked there, and the words for a screen that holds one question and two or three buttons.
# The buttons are the question's own choices without "decide later". A choice added to the question that has no words
# here sends the person to the sheet with every open question instead; a test keeps the two lists equal.
QUESTIONS = {
    "public_pages": (("pages_place", "pages_connect", "pages_status"), "ポリシーとサポートのページを、どこに置きますか？", None,
                     {"existing": "すでにあるURL", "github_pages": "GitHub Pages", "own_site": "自分のサイト"}),
    "listing_copy": (("listing_copy", "listing_languages", "listing_tone"), "ストアの紹介文は、誰が書きますか？", None,
                     {"draft": "下書きを頼む", "self": "自分で書く"}),
    "contacts": (("contact_public", "contact_private", "contact_ready"), "ストアに載せる連絡先は、どれにしますか？",
                 "選んだ種類のアドレスが、ストアに表示されます。", {"app": "アプリ専用", "shared": "共通の窓口", "personal": "個人のアドレス"}),
    "testers": (("tester_plan", "tester_count", "tester_emails"), "テストには、誰が参加しますか？", None,
                {"self": "自分だけ", "others": "ほかの人も"}),
}
UNDECIDED = {PENDING, "later"}


def question(step, profile, release):
    """What the Mac app's simple view asks for a step an answer settles (journey.DECIDED), or None when nothing of the
    step is open. With `options` the app shows the question and one button for each choice, and saves the one pressed
    with `start --app <ID> --missing --answers-json`. Without them (a follow-up question, free text, more choices than
    fit) the app opens the sheet that lists every open question. Nothing is read from the app folder and nothing is saved."""
    entry = QUESTIONS.get(step["code"])
    if not entry or step["state"] == "complete":
        return None
    keys, title, detail, words = entry
    waiting = [key for key in guide.open_keys(profile, release) if key in keys]
    if not waiting:
        return None
    if waiting[0] != keys[0]:
        return {"key": waiting[0], "options": []}
    choices = [item["value"] for item in guide.FIELDS[keys[0]]["options"] if item["value"] not in UNDECIDED]
    if set(choices) != set(words):
        return {"key": keys[0], "options": []}
    return {"key": keys[0], "title": title, **({"detail": detail} if detail else {}),
            "options": [{"value": value, "label": words[value]} for value in choices]}
