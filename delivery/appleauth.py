"""App Store Connect API tokens minted from a local API key. The key and token stay in the invoking process."""
import base64
import json
import os
import subprocess
import time
from pathlib import Path

import envnames

LIFETIME = 15 * 60  # Apple rejects tokens that live longer than 20 minutes.
KEY_PATH_ENV = "LAUNCHTOWER_ASC_KEY_PATH"
# The field names of the shared 1Password item, so `op run` can hand them over unchanged.
ISSUER_ENV = "APP_STORE_CONNECT_ISSUER_ID"
KEY_ID_ENV = "APP_STORE_CONNECT_API_KEY_ID"
KEY_CONTENT_ENV = "APP_STORE_CONNECT_API_KEY_CONTENT"


class AuthError(ValueError):
    pass


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def key_candidates(key_id):
    """Locations Apple documents for AuthKey_<id>.p8, preceded by an explicit override."""
    explicit = envnames.get(KEY_PATH_ENV).strip()
    if explicit and not explicit.startswith("op://"):
        yield Path(explicit).expanduser()
    name = f"AuthKey_{key_id}.p8"
    home = Path.home()
    for folder in (Path("private_keys"), home / "private_keys", home / ".private_keys",
                   home / ".appstoreconnect" / "private_keys"):
        yield folder / name


def transporter_key(key_id):
    """The AuthKey_<id>.p8 iTMSTransporter itself will read for -apiKey: it looks only in these folders (relative to the
    folder it runs in, then the home folder), never at LAUNCHTOWER_ASC_KEY_PATH or an environment variable."""
    if not key_id:
        return None
    home = Path.home()
    for folder in (Path("private_keys"), home / "private_keys", home / ".private_keys", home / ".appstoreconnect" / "private_keys"):
        try:
            if (folder / f"AuthKey_{key_id}.p8").is_file():
                return folder / f"AuthKey_{key_id}.p8"
        except OSError:
            continue
    return None


def find_key(key_id):
    if not key_id:
        return None
    for path in key_candidates(key_id):
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def der_to_raw(signature, size=32):
    """Convert an ASN.1 DER ECDSA signature to the fixed-width r||s form JWT requires."""
    try:
        if signature[0] != 0x30:
            raise ValueError()
        index = 2 if signature[1] < 0x80 else 2 + (signature[1] & 0x7F)
        values = []
        for _ in range(2):
            if signature[index] != 0x02:
                raise ValueError()
            length = signature[index + 1]
            number = signature[index + 2:index + 2 + length]
            if len(number) != length:
                raise ValueError()
            values.append(int.from_bytes(number, "big"))
            index += 2 + length
        return b"".join(value.to_bytes(size, "big") for value in values)
    except (IndexError, OverflowError, ValueError):
        raise AuthError("署名の形式を解釈できません。App Store Connect APIキー(ES256)か確認してください。") from None


def env_credentials():
    """(key id, issuer id, PEM text) from the variables a 1Password item with these field names provides, or None.
    An unresolved op:// reference counts as absent."""
    values = [os.environ.get(name, "").strip() for name in (KEY_ID_ENV, ISSUER_ENV, KEY_CONTENT_ENV)]
    if not all(values) or any(value.startswith("op://") for value in values):
        return None
    key_id, issuer, pem = values
    if "\\n" in pem and "\n" not in pem:  # some tools store a key on one line with escaped newlines
        pem = pem.replace("\\n", "\n")
    if not pem.startswith("-----BEGIN"):
        return None
    return key_id, issuer, pem + "\n"


def sign(data, key_path=None, key_pem=None):
    """DER ECDSA signature of data. A key given as text reaches openssl through a pipe and never touches the disk."""
    if key_pem is None:
        return subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(key_path)],
                              input=data, capture_output=True, timeout=20)
    read_fd, write_fd = os.pipe()
    try:
        os.write(write_fd, key_pem.encode())
        os.close(write_fd)
        write_fd = None
        return subprocess.run(["openssl", "dgst", "-sha256", "-sign", f"/dev/fd/{read_fd}"], input=data,
                              capture_output=True, timeout=20, pass_fds=(read_fd,))
    finally:
        os.close(read_fd)
        if write_fd is not None:
            os.close(write_fd)


def mint(key_id, issuer_id, key_path=None, now=None, key_pem=None):
    """Return an ES256 token for the App Store Connect API."""
    if not key_id or not issuer_id:
        raise AuthError("APIキーIDとIssuer IDを登録してください。")
    path = None
    if key_pem is None:
        path = Path(key_path) if key_path else find_key(key_id)
        if not path:
            raise AuthError(f"AuthKey_{key_id}.p8 が見つかりません。{KEY_PATH_ENV} に鍵ファイルのパスを渡してください。")
    issued = int(time.time() if now is None else now)
    header = {"alg": "ES256", "kid": key_id, "typ": "JWT"}
    claims = {"iss": issuer_id, "iat": issued, "exp": issued + LIFETIME, "aud": "appstoreconnect-v1"}
    signing_input = ".".join(b64url(json.dumps(part, separators=(",", ":")).encode())
                             for part in (header, claims))
    try:
        result = sign(signing_input.encode(), path, key_pem)
    except (OSError, subprocess.SubprocessError):
        raise AuthError("opensslを実行できません。opensslを入れるか、認証ランナーでトークンを渡してください。") from None
    if result.returncode != 0 or not result.stdout:
        raise AuthError("APIキーで署名できません。鍵が正しいか確認してください。")
    return signing_input + "." + b64url(der_to_raw(result.stdout))


class Minter:
    """Re-issues the token shortly before it expires so long uploads keep working."""

    def __init__(self, key_id, issuer_id, key_path=None, key_pem=None):
        self.key_id, self.issuer_id, self.key_path, self.key_pem = key_id, issuer_id, key_path, key_pem
        self.issued = 0
        self.value = ""

    def token(self, now=None):
        current = time.time() if now is None else now
        if not self.value or current - self.issued > LIFETIME - 120:
            self.value = mint(self.key_id, self.issuer_id, self.key_path, current, self.key_pem)
            self.issued = current
        return self.value
