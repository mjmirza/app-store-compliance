"""Draft the privacy policy and support page from the saved answers, as static HTML in Japanese and English.

The sentences are fixed (data/policy-sentences.json) and chosen by the answers; nothing is written by an AI, and a
sentence with no answer behind it does not exist. What the answers do not say is not written: a deletion time, that
requests are accepted and the names of services appear only when the person answered them. A draft is a starting point
and is marked as one until the person has read it and the command is run again with approval.

The contact email is read from the environment for one run and goes into the HTML pages and nowhere else: not into the
saved registration, the result, the log or any other file. The pages are written to a folder the person names, outside
the Launch Tower workspace. Nothing here uses the network."""
import html
import json
import os
import posixpath
import re
from datetime import date
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "policy-sentences.json"
ENV_EMAIL = "STOREGATE_PAGES_CONTACT_EMAIL"
ANSWERS_FILE = Path("listing") / "policy" / "answers.json"
EXTRA_FILE = "extra.{lang}.txt"
UNREADABLE = "ポリシー文の資料を読み込めません。文面は未確認です。"
LANGS = ("ja", "en")
REQUIRED = (("ads", "広告"), ("data", "データの扱い"), ("account_creation", "アプリ内でのアカウント作成"),
            ("age", "対象年齢"), ("purchases", "アプリ内課金・支援購入"))
CHOICES = {"ads": {"yes", "no"}, "data": {"local", "user_directed", "transmitted"}, "tracking": {"yes", "no"},
           "account_creation": {"yes", "no"}, "age": {"children", "general", "adults"},
           "purchases": {"yes", "no"}, "ai": {"yes", "no"}, "ugc": {"yes", "no"}}
ANSWER_KEYS = {"developer", "services", "purposes", "accepts_requests", "deletion_days"}
EMAIL = re.compile(r"[^@\s<>\"'()\\,;:]+@[^@\s<>\"'()\\,;:]+\.[^@\s<>\"'()\\,;:]+")
CAUSE = re.compile(r"always|nothing_collected|requests|requests_days|has:(developer|email|services|purposes)"
                   r"|answer:\w+=\w+|each:(data_types|purposes|services)")
NOTES = ["これは下書きです。法的助言ではありません。内容は、実際のアプリの動作と、ストアの申告（Data safety・App Privacy）に一致しているかを、本人が確認してください。",
         "メールアドレスは、出力したHTMLにだけ含まれます。Launch Towerの登録情報・ログ・承認票・この結果には書いていません。公開すると誰でも見られます。"]


def load(path=DATA):
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        for key in ("forbidden", "ui", "sections", "sentences", "data_type_labels", "purpose_labels", "requirements"):
            if key not in raw:
                raise KeyError(key)
        return raw
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError(UNREADABLE) from None


def forbidden_hits(text, lang, data):
    """The forbidden words found in a fixed text. Japanese words are matched as written, English ones as whole words."""
    hits = []
    for word in data["forbidden"][lang]:
        pattern = re.escape(word) if lang == "ja" else r"(?<![A-Za-z])" + re.escape(word) + r"(?![A-Za-z])"
        if re.search(pattern, text, re.IGNORECASE):
            hits.append(word)
    return hits


def text_value(value, label, limit):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable()
            or "@" in value or "op://" in value or "<" in value or ">" in value):
        # The value itself is never repeated: it may be an address.
        raise ValueError(f"{ANSWERS_FILE.as_posix()} の {label} を確認してください（{limit}文字以内。@・<・>は使えません。"
                         "メールアドレスは、ここには書きません）。")
    return value.strip()


def read_answers(repo):
    """The answers that are text or a number, kept beside the listing in the app's folder. Choices live in the profile."""
    path = Path(repo) / ANSWERS_FILE if repo else None
    if not path or not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError(f"{ANSWERS_FILE.as_posix()} をJSONとして読み込めません。") from None
    if not isinstance(raw, dict) or set(raw) - ANSWER_KEYS:
        raise ValueError(f"{ANSWERS_FILE.as_posix()} に使えるのは {', '.join(sorted(ANSWER_KEYS))} だけです。")
    result = {}
    if "developer" in raw:
        result["developer"] = text_value(raw["developer"], "developer", 100)
    if "services" in raw:
        names = raw["services"]
        if not isinstance(names, list) or len(names) > 30:
            raise ValueError(f"{ANSWERS_FILE.as_posix()} の services は、30件までの名前の配列にしてください。")
        seen = {}
        for name in names:
            cleaned = text_value(name, "services", 60)
            seen.setdefault(cleaned.lower(), cleaned)
        result["services"] = list(seen.values())
    if "purposes" in raw:
        codes = raw["purposes"]
        if not isinstance(codes, list) or not all(isinstance(code, str) for code in codes):
            raise ValueError(f"{ANSWERS_FILE.as_posix()} の purposes は、目的の語の配列にしてください。")
        result["purposes"] = list(dict.fromkeys(codes))
    if "accepts_requests" in raw:
        if type(raw["accepts_requests"]) is not bool:
            raise ValueError(f"{ANSWERS_FILE.as_posix()} の accepts_requests は true か false にしてください。")
        result["accepts_requests"] = raw["accepts_requests"]
    if "deletion_days" in raw:
        days = raw["deletion_days"]
        if type(days) is not int or not 1 <= days <= 365:
            raise ValueError(f"{ANSWERS_FILE.as_posix()} の deletion_days は、1〜365の整数にしてください。")
        result["deletion_days"] = days
    return result


def read_extra(repo, lang):
    """Paragraphs the person wrote themselves, put in as they are. Nothing is added to them."""
    path = Path(repo) / ANSWERS_FILE.parent / EXTRA_FILE.format(lang=lang) if repo else None
    if not path or not path.is_file():
        return []
    try:
        if path.stat().st_size > 20000:
            raise ValueError()
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        raise ValueError(f"{(ANSWERS_FILE.parent / EXTRA_FILE.format(lang=lang)).as_posix()} を読み込めません（20000バイト以内のUTF-8）。") from None
    return [" ".join(part.split()) for part in re.split(r"\n\s*\n", text) if part.strip()]


def email_from_env(environ=None):
    """The support address for this run, from the environment only. It is never stored, and no message repeats it."""
    value = (environ if environ is not None else os.environ).get(ENV_EMAIL, "").strip()
    if not value:
        raise ValueError(f"サポートページに載せるメールアドレスを、環境変数 {ENV_EMAIL} で渡してください"
                         "（引数では受け取りません。このアドレスはHTMLにだけ書きます）。")
    if len(value) > 254 or not value.isprintable() or value.startswith("op://") or not EMAIL.fullmatch(value):
        raise ValueError(f"{ENV_EMAIL} の形式を確認してください。アドレスの形式で、1件だけにします。")
    return value


def locales(target):
    """(base language, languages): Japanese and English among the store locales, the default language first."""
    found = []
    for locale in [target.get("default_language"), *(target.get("locales") or [])]:
        code = str(locale or "").lower()[:2]
        if code in LANGS and code not in found:
            found.append(code)
    return (found[0], found) if found else ("ja", ["ja"])


def state_from(values, answers, email, type_labels):
    """The answers as the draft reads them, or ValueError saying which are missing or contradict each other."""
    data = values.get("data")
    wanted = list(REQUIRED) + ([("tracking", "トラッキング")] if data == "transmitted" else [])
    missing = [label for key, label in wanted if values.get(key) not in CHOICES[key]]
    codes = [code.strip() for code in str(values.get("data_types") or "").split(",")
             if code.strip() and code.strip() != "pending"]
    if data == "transmitted" and not codes:
        missing.append("端末の外に送るデータの種類")
    if missing:
        raise ValueError("次の回答が未定のため、下書きを作れません。" + "、".join(missing)
                         + "。`intake` で回答するか、`start` の申告で回答してください。未回答を「なし」とは扱いません。")
    types = []
    for code in codes if data == "transmitted" else []:
        if code not in type_labels:
            raise ValueError(f"データの種類 {code} は、ポリシーの文にありません。回答を確認してください。")
        if code not in types:
            types.append(code)
    answered = {key: values[key] for key in CHOICES if values.get(key) in CHOICES[key]}
    # Content other users can see has left the device: "posts are shared" contradicts "nothing leaves the device".
    if data in ("local", "user_directed") and "yes" in (answered.get("ads"), answered.get("tracking"), answered.get("account_creation"),
                                                       answered.get("ugc")):
        raise ValueError("端末外へ個人データを送らないと回答しているのに、広告・トラッキング・アカウント作成・利用者の投稿のどれかが「あり」です。"
                         "回答が食い違っているため、下書きを作れません。見直してください。")
    # `intake` leaves tracking out when the data stays on the device, so there is nothing to answer there: a "yes" is a
    # contradiction (above), and anything else is taken as the device-only answer already says it.
    return {"answers": answered, "data_types": types, "purposes": answers.get("purposes", []),
            "services": answers.get("services", []), "developer": answers.get("developer", ""), "email": email,
            "accepts_requests": answers.get("accepts_requests") is True, "deletion_days": answers.get("deletion_days"),
            "nothing_collected": data in ("local", "user_directed") and answered.get("ads") == "no" and answered.get("account_creation") == "no"
            and answered.get("purchases") == "no" and answered.get("tracking", "no") == "no"}


def holds(cause, state):
    if cause == "always":
        return True
    if cause == "nothing_collected":
        return state["nothing_collected"]
    if cause == "requests":
        return state["accepts_requests"]
    if cause == "requests_days":
        return state["accepts_requests"] and state["deletion_days"] is not None
    if cause.startswith("has:"):
        return bool(state[cause[4:]])
    if cause.startswith("answer:"):
        key, _, value = cause[7:].partition("=")
        return state["answers"].get(key) == value
    raise ValueError(f"未対応の条件 {cause}")


def choose(state, data):
    """The sentences the answers select, in order: [{id, section, kind, template, values}]. A list sentence is one per item."""
    chosen = []
    for sentence in data["sentences"]:
        cause = sentence["cause"]
        if cause.startswith("each:"):
            kind = cause[5:]
            items = {"data_types": state["data_types"], "purposes": state["purposes"], "services": state["services"]}[kind]
            for item in items:
                if kind == "services":
                    values = {"service": item}
                else:
                    labels = data["data_type_labels" if kind == "data_types" else "purpose_labels"]
                    values = {"label": labels[item]}
                chosen.append({**sentence, "id": f"{sentence['id']}.{item}" if kind != "services" else sentence["id"],
                               "values": values})
        elif holds(cause, state):
            chosen.append({**sentence, "values": {}})
    return chosen


def fill(template, lang, values, state, today):
    """A template with its placeholders filled and escaped. The email becomes a mailto link; nothing else is HTML."""
    known = {"app": state["app"], "developer": state["developer"], "date": today.isoformat(),
             "deletion_days": str(state["deletion_days"] or "")}

    def replace(match):
        name = match.group(1)
        if name == "email":
            address = html.escape(state["email"], quote=True)
            return f'<a href="mailto:{address}">{address}</a>'
        if name == "label":
            return html.escape(values["label"][lang])
        if name == "service":
            return html.escape(values["service"])
        return html.escape(known[name])
    return re.sub(r"\{(\w+)\}", replace, template)


def rel(source, target):
    start, goal = source.rstrip("/") or ".", target.rstrip("/") or "."
    path = posixpath.relpath(goal, start)
    return "./" if path == "." else path + "/"


STYLE = ("body{margin:0;font:16px/1.7 system-ui,-apple-system,'Hiragino Sans','Noto Sans JP',sans-serif;"
         "background:var(--bg);color:var(--fg)}:root{--bg:#fff;--fg:#1c1c1e;--muted:#6b6b70;--line:#d8d8dc;--accent:#0a60d0;"
         "--draft:#fff4d6}@media(prefers-color-scheme:dark){:root{--bg:#161618;--fg:#f2f2f4;--muted:#a0a0a8;--line:#3a3a40;"
         "--accent:#7db4ff;--draft:#4a3b10}}main{max-width:42rem;margin:0 auto;padding:1.5rem 1rem 3rem}"
         "h1{font-size:1.6rem;line-height:1.3}h2{font-size:1.15rem;margin:2rem 0 .5rem;padding-top:1rem;"
         "border-top:1px solid var(--line)}a{color:var(--accent)}nav{margin-top:2.5rem;color:var(--muted)}"
         "nav a{margin-right:1rem}.draft{background:var(--draft);border:1px solid var(--line);padding:.75rem 1rem;"
         "border-radius:8px;font-weight:600}")


def page(lang, title, body, banner, nav, draft):
    marker = '<meta name="storegate-draft" content="unreviewed">\n' if draft else ""
    return (f'<!doctype html>\n<html lang="{lang}">\n<head>\n<meta charset="utf-8">\n'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">\n{marker}'
            f'<title>{html.escape(title)}</title>\n<style>{STYLE}</style>\n</head>\n<body>\n<main>\n'
            f'{banner}<h1>{html.escape(title)}</h1>\n{body}<nav>{nav}</nav>\n</main>\n</body>\n</html>\n')


def build(state, data, languages, base, extras, today, approved=False):
    """(files, sentence ids, notes) for every page of every language. Each used fixed text is checked for forbidden words."""
    chosen = choose(state, data)
    used = {item["id"] for item in chosen}
    for item in chosen:
        for lang in languages:
            hits = forbidden_hits(item[lang], lang, data)
            if hits:
                raise ValueError(f"文 {item['id']} に断定的な語 {'、'.join(hits)} があります。資料を直してください。")
    files, notes = {}, []
    ui = data["ui"]
    for lang in languages:
        prefix = "" if lang == base else lang + "/"
        for name in ("draft_banner", "privacy_title", "support_title", "privacy_link", "support_link", "language_name"):
            hits = forbidden_hits(ui[name][lang], lang, data)
            if hits:
                raise ValueError(f"表示文 {name} に断定的な語 {'、'.join(hits)} があります。資料を直してください。")
        banner = "" if approved else f'<p class="draft" data-storegate-draft>{html.escape(ui["draft_banner"][lang])}</p>\n'
        titles = {key: ui[key][lang].replace("{app}", state["app"]) for key in ("privacy_title", "support_title", "index_title")}
        for name in ("privacy", "support"):
            body = []
            for section in (item for item in data["sections"] if item["page"] == name):
                rows = [item for item in chosen if item["section"] == section["id"]]
                if not rows:
                    continue
                body.append(f"<h2>{html.escape(section['heading'][lang])}</h2>")
                open_list = False
                for item in rows:
                    text = fill(item[lang], lang, item["values"], state, today)
                    if item["kind"] == "li":
                        body.append("<ul>" if not open_list else "")
                        open_list = True
                        body.append(f"<li>{text}</li>")
                    else:
                        body.append("</ul>" if open_list else "")
                        open_list = False
                        body.append(f"<p>{text}</p>")
                body.append("</ul>" if open_list else "")
            if name == "privacy" and extras.get(lang):
                body.append(f"<h2>{html.escape(ui['more_heading'][lang])}</h2>")
                body += [f"<p>{html.escape(text)}</p>" for text in extras[lang]]
                for text in extras[lang]:
                    hits = forbidden_hits(text, lang, data)
                    if hits:
                        notes.append(f"補足（{lang}）に断定的な語（{'、'.join(hits)}）があります。事実と合っているか確認してください。")
            here = f"{prefix}{name}"
            links = [f'<a href="{rel(here, prefix + other)}">{html.escape(ui[other + "_link"][lang])}</a>'
                     for other in ("privacy", "support") if other != name]
            links += [f'<a href="{rel(here, ("" if other == base else other + "/") + name)}" hreflang="{other}">'
                      f'{html.escape(ui["language_name"][other])}</a>' for other in languages if other != lang]
            files[f"{here}/index.html"] = page(lang, titles[f"{name}_title"], "\n".join(part for part in body if part) + "\n",
                                               banner, " ".join(links), not approved)
        links = [f'<li><a href="{rel(prefix.rstrip("/"), prefix + other)}">{html.escape(ui[other + "_link"][lang])}</a></li>'
                 for other in ("privacy", "support")]
        nav = " ".join(f'<a href="{rel(prefix.rstrip("/"), "" if other == base else other + "/")}" hreflang="{other}">'
                       f'{html.escape(ui["language_name"][other])}</a>' for other in languages if other != lang)
        files[f"{prefix}index.html"] = page(lang, titles["index_title"], "<ul>\n" + "\n".join(links) + "\n</ul>\n",
                                            banner, nav, not approved)
    return files, sorted(used), notes


def gaps(state, target_contact_public=None):
    """What the answers leave unsaid that a store's own page asks a policy to cover. These are not written for the person."""
    found = []
    if state["answers"].get("data") == "transmitted":
        if not state["purposes"]:
            found.append("データの利用目的が未回答です。Google Playは、データをどう使うかの開示を求めています。"
                         f"{ANSWERS_FILE.as_posix()} の purposes に目的の語（app_features, account, analytics, diagnostics, advertising, support）を書いてください。")
        if not state["services"]:
            found.append("利用しているサービス（SDKを含む）の名前が未回答です。Google Playは、共有先の種類の開示を求めています。"
                         f"{ANSWERS_FILE.as_posix()} の services に書いてください。")
    if not state["developer"]:
        found.append("提供者の名前が未回答です。書く場合は developer に書いてください。")
    if state["answers"].get("account_creation") == "yes" and not state["accepts_requests"]:
        found.append("アカウントを作成できるアプリは、削除を依頼できるWebページが必要です。依頼を受け付ける場合は accepts_requests を true にしてください。")
    if state["answers"].get("age") == "children":
        found.append("子どもを対象に含むアプリは、GoogleのFamilies policyなどの追加の要件があります。この下書きだけでは足りません。")
    if state["accepts_requests"] and state["deletion_days"] is None:
        found.append("削除までの期間は回答がないため、書いていません。")
    if target_contact_public == "personal":
        found.append("ストアに表示される連絡先に個人のアドレスを選んでいます。このページに載せると誰でも見られます。")
    return found


def same_or_inside(path, guarded):
    """Whether `path` is `guarded` or under it, compared by device and inode of each existing ancestor, so a name that
    differs only in letter case or Unicode form on a case-insensitive volume still matches."""
    try:
        target = guarded.stat()
    except OSError:
        return False
    for candidate in (path, *path.parents):
        try:
            info = candidate.stat()
        except OSError:
            continue
        if (info.st_dev, info.st_ino) == (target.st_dev, target.st_ino):
            return True
    return False


def check_out(out, workspace, root):
    """The folder the pages go to: new or empty, not a link, and outside the Launch Tower workspace and the playbook itself."""
    path = Path(out).expanduser()
    if path.is_symlink():
        raise ValueError("出力先にリンクは指定できません。")
    resolved = path.resolve()
    for guarded in (Path(workspace), Path(root)):
        if same_or_inside(resolved, guarded):
            raise ValueError("出力先は、Launch Towerの作業領域とリポジトリの外のフォルダにしてください。")
    if resolved.exists() and (not resolved.is_dir() or any(resolved.iterdir())):
        raise ValueError("出力先は、新しいフォルダか空のフォルダにしてください。既存のファイルは上書きしません。")
    if not resolved.parent.is_dir():
        raise ValueError("出力先の親フォルダが見つかりません。")
    return resolved


def write(out, files):
    """The files written under `out`; every file and folder made here is removed again when one of them fails."""
    made = []
    try:
        out.mkdir(exist_ok=True)
        for name, text in sorted(files.items()):
            path = out / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            made.append(path)
    except OSError:
        for path in made:
            path.unlink(missing_ok=True)
        for path in sorted(out.rglob("*"), reverse=True):
            if path.is_dir():
                path.rmdir()
        raise ValueError("ファイルを書き出せませんでした。出力先を確認してください。") from None
    # No digest of a page: every page holds the support address, and a digest would let a guessed address be checked.
    return [{"path": name, "bytes": len(text.encode())} for name, text in sorted(files.items())]


def draft(app, values, target, repo, out, workspace, root, environ=None, today=None, approved=False, data=None):
    """The whole command: read the answers, draw the pages, write them. The result never holds the email."""
    data = data or load()
    today = today or date.today()
    out_path = check_out(out, workspace, root)
    answers = read_answers(repo)
    for code in answers.get("purposes", []):
        if code not in data["purpose_labels"]:
            raise ValueError(f"目的 {code} は使えません。{', '.join(data['purpose_labels'])} から選んでください。")
    email = email_from_env(environ)
    base, languages = locales(target)
    state = state_from(values, answers, email, data["data_type_labels"])
    state["app"] = app
    extras = {lang: read_extra(repo, lang) for lang in languages}
    files, used, notes = build(state, data, languages, base, extras, today, approved)
    written = write(out_path, files)
    open_gaps = gaps(state, target.get("contact_public"))
    return {"state": "approved" if approved else "draft", "languages": languages, "base_language": base,
            "out": str(out_path), "files": written, "sentences": used, "gaps": open_gaps, "contact": "included",
            "notes": [*notes, *NOTES, *(["承認済みとして、下書きの帯と印を付けずに出力しました。"] if approved else
                                        ["下書きの帯と印が付いています。内容を確認して承認したら、`--approved` を付けて出力し直してください。"])],
            "requirements": [{key: item[key] for key in ("id", "store", "fact", "source_url", "verified_on")}
                             for item in data["requirements"] if item["status"] == "verified"]}
