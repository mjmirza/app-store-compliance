"""Keep the output of a build and its pre-build check, with secrets masked before anything is written.

The log is for finding out why a build stopped. Signing values (from the environment, a 1Password runner, or a
signing.properties file) are masked here, so neither the log file, the summary nor the ledger ever holds them."""
import base64
from collections import deque
from datetime import datetime
import os
from pathlib import Path
import re
from urllib.parse import quote, quote_plus

MASK = "***"
KEEP_LOGS = 5
SECTION_BYTES = 1_000_000
EXCERPT_LINES = 8
SECRET_ENV = re.compile(r"PASSWORD|PASSWD|PASSPHRASE|SECRET|TOKEN|CREDENTIAL|PRIVATE|SIGNIN|CONTACT|KEY_CONTENT|_KEY$|_PASS$"
                        r"|_PW$|^PW_|_PW_|_PWD$|_PWD_|_B64$|_BASE64$|AUTH(?!OR)", re.I)
PROPERTIES_NAME = re.compile(r"(?:key|keystore|[\w.-]*signing[\w.-]*)\.properties\Z", re.I)
# Build settings that hold signing values beside ordinary ones: only the values of secret-looking keys are taken.
SHARED_PROPERTIES = re.compile(r"(?:gradle|local)\.properties\Z", re.I)
SECRET_PROPERTY = re.compile(r"pass|secret|token|credential|private|key|auth|(?:^|[._-])pw(?:$|[._-])", re.I)
SKIPPED_FOLDERS = {"build", ".build", "node_modules", "Pods", ".git", ".gradle", ".dart_tool", "DerivedData", ".cxx",
                   ".venv", "venv"}
# Signing files are looked for this many folders below the app folder (a monorepo's apps/<name>/android/app is four),
# nearest first, and the search stops after this many folders so a large tree cannot hold up a build.
PROPERTY_DEPTH = 6
PROPERTY_FOLDERS = 20_000
# A value of two or three characters is masked only as a word of its own, and only when its name says it is a
# password: a short flag (`yes`, `on`), a short number (`PASSWORD_MIN_LENGTH=12`) or a one-character value cannot
# be told apart from the rest of a log.
PASSWORD_NAME = re.compile(r"pass|pwd|(?:^|[._-])pw(?:$|[._-])", re.I)
NOT_SECRET = {"true", "false", "none", "null", "yes", "no", "on", "off", "nil"}
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
# `pw` only as a word of its own (`pw=`, `STORE_PW:`), so pwm, rpw and the like stay readable.
SECRET_WORD = (r"(?:password|passwd|passphrase|pwd|(?<![a-z])pw(?![a-z])|secret|token|api[_-]?key|credential|storepass"
               r"|keypass|private[_-]?key)")
# Kotlin's fallback after a secret-looking name, `storePassword = System.getenv("X") ?: "value"`: the literal is masked.
ELVIS = re.compile(r"\?:[ \t]*(\"[^\"\n]*\"|'[^'\n]*')")
SECRET_BEFORE = re.compile(SECRET_WORD, re.I)
ELVIS_LOOKBACK = 160
# A known value is also masked as a URL query, form or Base64 would carry it. Longer values (a key file) are left whole.
ENCODED_LIMIT = 1024

PATTERNS = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), MASK),
    (re.compile(r"(?i)(authorization:\s*(?:bearer|basic|token)\s+)\S+"), r"\1" + MASK),
    (re.compile(r"(?i)(--?(?:storepass|keypass|ks-pass|key-pass|password|token|secret)(?:\s*=\s*|\s+))\S+"), r"\1" + MASK),
    # The name before the secret word is left as it is, so the match starts at the word. `name = value`, `name: value`
    # and Groovy's method-call form `storePassword 'value'` (only a quoted value, so prose and getenv(...) stay).
    # (?=(x))\2 takes the name's tail without giving any of it back (Python 3.9 has no possessive quantifier).
    # An unquoted value runs to the end of its line, so a pass phrase with spaces or commas is masked whole; it stops
    # before a following `, name=` pair (a printed settings object) and never reaches the next line.
    (re.compile(r"(?i)(" + SECRET_WORD + r"(?=([\w.-]{0,40}))\2(?:[\"']?[ \t]*[=:][ \t]*|[ \t]+(?=[\"'])))"
                r"(\"[^\"\n]*\"|'[^'\n]*'|[^\s,;](?:[^\n,;]|[,;](?![ \t]*[\w.-]+[ \t]*[=:]))*)"), r"\1" + MASK),
    (re.compile(r"\bpass:[^\s\"']+"), "pass:" + MASK),
    (re.compile(r"op://[^\s\"']+"), "op://" + MASK),
    (re.compile(r"(?<![\w-])eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}"), MASK),
    (re.compile(r"\b(?:ya29\.[\w.-]+|gh[pousr]_[A-Za-z0-9]{20,}|AIza[\w-]{30,})"), MASK),
    (re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@"), r"\1" + MASK + "@"),
    (re.compile(r"(?<![\w.+-])[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"), MASK),
)


class Word(str):
    """A short known value, masked only where it stands as a word of its own (not inside a longer word or number)."""


def property_entries(path):
    """Names and values of a signing properties file, read only to mask the values. File and folder locations are left
    readable. In gradle.properties and local.properties only the values of secret-looking keys are taken."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    shared = bool(SHARED_PROPERTIES.match(Path(path).name))
    entries = []
    for line in text.splitlines():
        match = re.match(r"\s*([^#!\s=:][^=:]*?)\s*[=:]\s*(.*?)\s*$", line)
        if match and not re.search(r"file|path|dir", match[1], re.I) and (not shared or SECRET_PROPERTY.search(match[1])):
            entries.append((match[1], match[2]))
    return entries


def property_files(repo, argvs, environment):
    found = set()
    root = Path(repo)
    queue, seen = deque([(root, 0)]), 0
    while queue and seen < PROPERTY_FOLDERS:
        folder, depth = queue.popleft()
        seen += 1
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            try:
                is_folder = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_folder:
                if depth < PROPERTY_DEPTH and entry.name not in SKIPPED_FOLDERS:
                    queue.append((Path(entry.path), depth + 1))
            elif PROPERTIES_NAME.match(entry.name) or SHARED_PROPERTIES.match(entry.name):
                found.add(Path(entry.path))
    named = [token for argv in argvs for token in argv] + [value for value in environment.values()]
    for value in named:
        value = value.rsplit("=", 1)[-1]
        if value.endswith(".properties") and len(value) < 1024 and (root / value).is_file():
            found.add(root / value)
    return found


def secret_values(repo, argvs, environment):
    entries = [(name, value) for name, value in environment.items() if SECRET_ENV.search(name)]
    for path in property_files(repo, argvs, environment):
        entries.extend(property_entries(path))
    pieces, words = set(), set()
    for name, value in entries:
        for piece in (value, *value.splitlines()):
            piece = piece.strip()
            if piece.lower() in NOT_SECRET:
                continue
            if len(piece) >= 4:
                pieces.add(piece)
            elif len(piece) >= 2 and not piece.isdigit() and PASSWORD_NAME.search(name):
                words.add(piece)
    pieces.update(form for piece in list(pieces) for form in encoded(piece))
    # Longest first, so a value inside another is never masked first; the short words come last.
    return sorted(pieces, key=len, reverse=True) + [Word(word) for word in sorted(words - pieces, key=len, reverse=True)]


def encoded(value):
    """The forms a known value takes in a URL or as Base64, each only when it differs from the value itself."""
    if len(value) > ENCODED_LIMIT:
        return set()
    raw = value.encode("utf-8")
    forms = {quote(value, safe=""), quote_plus(value), base64.b64encode(raw).decode(),
             base64.urlsafe_b64encode(raw).decode()}
    forms |= {form.rstrip("=") for form in forms}
    return {form for form in forms if form != value and len(form) >= 4}


def elvis(match):
    """Masks the fallback literal when a secret-looking name stands earlier on the same line, within a short reach."""
    start = match.string.rfind("\n", max(0, match.start() - ELVIS_LOOKBACK), match.start()) + 1
    before = match.string[max(start, match.start() - ELVIS_LOOKBACK):match.start()]
    return "?: " + MASK if SECRET_BEFORE.search(before) else match.group(0)


def redact(text, secrets=()):
    for value in secrets:
        if isinstance(value, Word):
            text = re.sub(r"(?<![0-9A-Za-z])" + re.escape(value) + r"(?![0-9A-Za-z])", MASK, text)
        else:
            text = text.replace(value, MASK)
    for pattern, replacement in PATTERNS:
        text = pattern.sub(replacement, text)
    return ELVIS.sub(elvis, text)


def excerpt(text, limit=EXCERPT_LINES):
    """The part of an output a person reads first: Gradle's "What went wrong" block, otherwise the last lines."""
    rows = [row.rstrip() for row in text.splitlines() if row.strip()]
    starts = [index for index, row in enumerate(rows) if "What went wrong" in row]
    if starts:
        rows = rows[starts[-1]:]
        end = next((index for index, row in enumerate(rows) if row.startswith("* Try")), len(rows))
        rows = rows[:end][:limit]
    return [row[:200] for row in rows[-limit:]]


class BuildLog:
    """One file per attempt under <workspace>/logs/<app>/<release>/, readable by the owner only."""

    def __init__(self, workspace, release, secrets=()):
        self.folder = (Path(workspace) / "logs" / release["app"]
                       / "-".join(release[key] for key in ("platform", "version", "build", "track")))
        self.secrets = tuple(secrets)
        self.path = None
        self.excerpt = []

    def add(self, title, argv, returncode, output):
        output = output or b""
        cut = len(output) > SECTION_BYTES
        # Masked as a whole before it is shortened, so a value cannot survive by being split at the cut.
        text = redact(ANSI.sub("", output.decode("utf-8", errors="replace")), self.secrets)
        text = text[-SECTION_BYTES:] if cut else text
        self.excerpt = excerpt(text)
        if self.path is None:
            self.create()
        status = "時間内に完了せず中断" if returncode is None else f"終了コード {returncode}"
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(f"## {title}（{status}）\n$ {redact(' '.join(argv), self.secrets)}\n"
                         + ("（先頭は省略）\n" if cut else "") + text.rstrip("\n") + "\n\n")

    def create(self):
        self.folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        for old in sorted(self.folder.glob("*.log"))[:-(KEEP_LOGS - 1)]:
            old.unlink(missing_ok=True)
        self.path = self.folder / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".log")
        os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
