"""Find text that looks like a contact address, a phone number, a URL or a secret.

One place for every check that refuses such text in an answer or a note, so the stores' contact
addresses, tester addresses, review sign-ins and keys never reach the draft, the profile, the ledger,
logs or standard output. It only says which kinds it found; it never returns or repeats the value.

The text is folded before it is read: NFKC (full-width and small forms such as ＠ and ﹫ become @,
full-width digits become ASCII), percent-encoding (%40), and the spelled-out forms "name (at) host
(dot) jp" and "name at host dot jp". A date, a version, a build number or "No.1" is not a phone
number: a phone number starts with 0 or +, or has the shape of a North American number.
"""

import re
import unicodedata
from urllib.parse import unquote

KINDS = ("email", "phone", "url", "secret")
LABELS = {"email": "メールアドレス", "phone": "電話番号", "url": "URL", "secret": "認証情報"}

_SPELLED_DOT = r"(?:\s*[(\[{<]\s*(?:dot|ドット)\s*[)\]}>]\s*|\s+dot\s+)"
_DOT = rf"(?:\.|{_SPELLED_DOT})"
# Every search starts from a fixed anchor and reads a bounded window, so a long run of letters or digits
# costs linear time (an unanchored "[\w.]+@" scan is quadratic on such a run).
AT_TOKEN = re.compile(r"@|[(\[{<]\s*(?:at|アットマーク|アット)\s*[)\]}>]|アットマーク|あっとまーく|(?<=\s)at(?=\s)",
                      re.IGNORECASE)
LOCAL_CHAR = re.compile(r"[\w.+'-]")
DOMAIN = re.compile(rf"\s*[\w-]{{1,63}}(?:{_DOT}[\w-]{{1,63}}){{0,10}}{_DOT}[a-z]{{2,24}}", re.IGNORECASE)
SPELLED_START = re.compile(rf"\s*[\w-]{{1,63}}{_SPELLED_DOT}", re.IGNORECASE)
WINDOW = 400
BARE_AT = re.compile(r"[^\s@]@[^\s@]")
URL = re.compile(r"\b[a-z][a-z0-9+.-]{1,20}://|\bwww\.[\w-]{1,63}\.|\b(?:mailto|tel|sms|callto):", re.IGNORECASE)
_SEP = r"[\s.\-‐‑‒–—―ー−]"
PHONE = re.compile(
    r"(?<![\w.])(?:"
    rf"\+\d[\d\s().\-]{{6,24}}\d"                                   # +81 90 1234 5678, +1 (555) 123-4567
    rf"|\(0\d{{1,4}}\)\s*\d{{1,4}}{_SEP}?\d{{3,4}}"                 # (03) 1234-5678
    rf"|0\d{{1,4}}{_SEP}\d{{1,4}}{_SEP}\d{{3,4}}"                   # 090-1234-5678, 03-1234-5678
    r"|0\d{9,10}"                                                  # 09012345678, 0312345678
    r"|\(\d{3}\)\s*\d{3}[\s.\-]\d{4}|\d{3}[\-.]\d{3}[\-.]\d{4}"   # (555) 123-4567, 555-123-4567
    r")(?![\w])")
SECRET_WORD = (r"password|passwd|passphrase|passcode|pass|pwd|pw|pin|secret|client[_ -]?secret|token|"
               r"access[_ -]?token|api[_ -]?key|apikey|access[_ -]?key|private[_ -]?key|"
               r"パスワード|暗証番号|トークン|秘密鍵|APIキー|アクセスキー")
SECRET = re.compile(
    rf"(?<![a-z])(?:{SECRET_WORD})\s{{0,8}}[:=]\s{{0,8}}\S"
    r"|-----BEGIN [A-Z ]{0,40}(?:PRIVATE KEY|CERTIFICATE)-----"
    r"|\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|xox[abpr]-[A-Za-z0-9-]{10,}"
    r"|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|ya29\.[0-9A-Za-z_-]{20,})"
    r"|\bop://",
    re.IGNORECASE)


def normalize(text):
    """Fold the text so that disguised forms read the same as plain ones."""
    text = unicodedata.normalize("NFKC", str(text or ""))
    for _ in range(3):
        decoded = unquote(text)
        if decoded == text:
            break
        text = unicodedata.normalize("NFKC", decoded)
    return text


SCALE_SUFFIX = re.compile(r"@[1-4]x(?=[._-]|\b)", re.IGNORECASE)


def _phone(folded):
    for match in PHONE.finditer(folded):
        text = match.group(0)
        digits = sum(c.isdigit() for c in text)
        if text.startswith("+"):
            if 8 <= digits <= 15:
                return True
        elif text.lstrip("(").startswith("0"):
            if 10 <= digits <= 11:
                return True
        elif digits == 10:
            return True
    return False


def _email(folded):
    for token in AT_TOKEN.finditer(folded):
        before = folded[max(0, token.start() - 8):token.start()].rstrip()
        if not before or not LOCAL_CHAR.fullmatch(before[-1]):
            continue
        after = folded[token.end():token.end() + WINDOW]
        if token.group(0).strip().lower() == "at" and not SPELLED_START.match(after):
            continue
        if DOMAIN.match(after):
            return True
    return False


def kinds(text):
    """The kinds of private value the text appears to hold, in KINDS order. Never the value itself."""
    folded = normalize(text)
    found = set()
    unscaled = SCALE_SUFFIX.sub("", folded)
    if BARE_AT.search(unscaled) or _email(unscaled):
        found.add("email")
    if URL.search(folded):
        found.add("url")
    if _phone(folded):
        found.add("phone")
    if SECRET.search(folded):
        found.add("secret")
    return tuple(kind for kind in KINDS if kind in found)


def has_private(text):
    return bool(kinds(text))


def describe(found):
    """A Japanese list of what was found, for a refusal message that does not repeat the value."""
    return "・".join(LABELS[kind] for kind in found)


def refusal(found, what="この欄"):
    return f"{what}に{describe(found)}のような値は入れないでください（保存も表示もしません）。"


def refuse(text, what="メモ"):
    """Raise ValueError when the text holds a private value. The message never repeats the value."""
    found = kinds(text)
    if found:
        raise ValueError(refusal(found, what))
    return text
