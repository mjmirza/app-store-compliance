"""Store API clients. Credentials remain in the invoking process."""
import base64
import binascii
import json
import os
import re
import time
from pathlib import Path
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

import appleauth
import envnames


class StoreError(ValueError):
    def __init__(self, message, uncertain=False, status=None):
        super().__init__(message)
        self.uncertain = uncertain
        self.status = status


# A version whose draft can be edited: a new one, or one that came back from App Review (Apple's help, "Manage a submission
# with unresolved issues", read 2026-12-16, has rejected items edited and resubmitted). The store refuses what it does not take.
RETURNED = {"REJECTED", "METADATA_REJECTED", "DEVELOPER_REJECTED", "INVALID_BINARY"}
EDITABLE = {"PREPARE_FOR_SUBMISSION", *RETURNED}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_SCOPE = "https://www.googleapis.com/auth/androidpublisher"
GOOGLE_TOKEN_LIFETIME = 3600
SERVICE_ACCOUNT_LIMIT = 64 * 1024


def service_account_problem(data):
    """What is wrong with a parsed service account JSON, in words that never repeat a value; None when it can be used."""
    if not isinstance(data, dict) or data.get("type") != "service_account":
        return "サービスアカウントの鍵（type が service_account のJSON）ではありません。"
    if not isinstance(data.get("client_email"), str) or "@" not in data["client_email"]:
        return "サービスアカウントJSONに client_email がありません。"
    key = data.get("private_key")
    if not isinstance(key, str) or not key.lstrip().startswith(("-----BEGIN PRIVATE KEY-----", "-----BEGIN RSA PRIVATE KEY-----")):
        return "サービスアカウントJSONに private_key（PEM）がありません。"
    if data.get("token_uri", GOOGLE_TOKEN_URL) != GOOGLE_TOKEN_URL:
        # The signed assertion only ever goes to Google's own token endpoint.
        return "サービスアカウントJSONの token_uri が Google のトークン取得先ではありません。"
    return None


def service_account(supplied):
    """The service account from the auth_env value: the JSON itself (as `op run` hands it over) or the path of the
    JSON file. None when the value is neither, which is an access token a runner minted. Contents are never shown."""
    text = supplied.strip()
    if not text.startswith("{"):
        # A token minted by a runner never starts like a path or ends in .json, so such a value that names no file is
        # a mistyped or moved key path: refused here, never sent to Google as a bearer token.
        looks_like_path = text.startswith(("/", "~", "./", "../")) or text.lower().endswith(".json")
        try:
            path = Path(text).expanduser()
            if not path.is_file():
                if looks_like_path:
                    raise StoreError("サービスアカウントJSONのファイルが見つかりません。auth_env に渡したパスを確かめてください（パスは表示しません）。")
                return None
            if path.stat().st_size > SERVICE_ACCOUNT_LIMIT:
                raise StoreError("サービスアカウントJSONが大きすぎます。鍵のファイルを指定しているか確認してください。")
            text = path.read_text(encoding="utf-8")
        except (OSError, ValueError) as exc:
            if isinstance(exc, StoreError):
                raise
            return None
    try:
        data = json.loads(text)
    except ValueError:
        raise StoreError("サービスアカウントJSONとして読めません（中身は表示しません）。") from None
    if problem := service_account_problem(data):
        raise StoreError(problem)
    return data


def play_credential_kind(supplied):
    """What an auth_env value for Play is, read offline and never shown: ("service_account", ""), ("token", "") or
    ("invalid", the problem in words)."""
    try:
        return ("service_account", "") if service_account(supplied) else ("token", "")
    except StoreError as exc:
        return "invalid", str(exc)


class GoogleMinter:
    """Access tokens for the Play Developer API, made from a service account key in this process: an RS256 assertion
    signed by openssl through a pipe (the key never touches the disk), exchanged at Google's token endpoint only, kept
    in memory and made again shortly before it expires or after a 401."""

    def __init__(self, account, opener, clock=time.time):
        self.account, self.opener, self.clock = account, opener, clock
        self.value, self.expires = "", 0.0

    def assertion(self, issued):
        header = {"alg": "RS256", "typ": "JWT"}
        if isinstance(self.account.get("private_key_id"), str):
            header["kid"] = self.account["private_key_id"]
        claims = {"iss": self.account["client_email"], "scope": GOOGLE_SCOPE, "aud": GOOGLE_TOKEN_URL,
                  "iat": issued, "exp": issued + GOOGLE_TOKEN_LIFETIME}
        signing_input = ".".join(appleauth.b64url(json.dumps(part, separators=(",", ":")).encode()) for part in (header, claims))
        pem = self.account["private_key"].replace("\\n", "\n")
        try:
            result = appleauth.sign(signing_input.encode(), key_pem=pem if pem.endswith("\n") else pem + "\n")
        except (OSError, ValueError):
            raise StoreError("opensslを実行できません。opensslを入れるか、認証ランナーでアクセストークンを渡してください。") from None
        if result.returncode != 0 or not result.stdout:
            raise StoreError("サービスアカウントの鍵で署名できません。鍵が正しいか確認してください（中身は表示しません）。")
        return signing_input + "." + appleauth.b64url(result.stdout)

    def token(self):
        now = self.clock()
        if self.value and now < self.expires - 120:
            return self.value
        issued = int(now)
        body = urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                          "assertion": self.assertion(issued)}).encode()
        request = Request(GOOGLE_TOKEN_URL, body, {"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
        try:
            with self.opener.open(request, timeout=30) as response:
                payload = json.loads(response.read(64 * 1024) or b"{}")
        except HTTPError as exc:
            raise StoreError(f"サービスアカウントでアクセストークンを取得できません（HTTP {exc.code}）。鍵が無効になっていないか、"
                             "Google Cloud で鍵とサービスアカウントの状態を確認してください。", status=exc.code) from None
        except (URLError, OSError, ValueError, HTTPException):
            raise StoreError("Googleのトークン取得先と通信できません。ネットワークを確認して再実行してください。") from None
        value = payload.get("access_token") if isinstance(payload, dict) else None
        if not isinstance(value, str) or not value or not value.isprintable() or " " in value:
            raise StoreError("Googleのトークン取得先の応答にアクセストークンがありません。")
        try:
            lifetime = max(60, min(int(payload.get("expires_in", GOOGLE_TOKEN_LIFETIME)), GOOGLE_TOKEN_LIFETIME))
        except (TypeError, ValueError):
            lifetime = GOOGLE_TOKEN_LIFETIME
        self.value, self.expires = value, now + lifetime
        return value

    def invalidate(self):
        self.value, self.expires = "", 0.0


class Client:
    def __init__(self, base, target):
        self.base = base
        name = target.get("auth_env")
        supplied = os.environ.get(name, "").strip() if name else ""
        self.minter = None
        self.opener = build_opener(NoRedirect())
        apple = urlparse(base).netloc == "api.appstoreconnect.apple.com"
        google = urlparse(base).netloc == "androidpublisher.googleapis.com"
        account = service_account(supplied) if google and supplied and not supplied.startswith("op://") else None
        if account:
            self.minter = GoogleMinter(account, self.opener)
            self._token = ""
        elif supplied and not supplied.startswith("op://"):
            self._token = supplied
        elif apple and (shared := appleauth.env_credentials()):
            # The shared key arrives as environment variables (for example through `op run`). It is used from memory only.
            self.minter = appleauth.Minter(shared[0], shared[1], key_pem=shared[2])
            self._token = ""
        elif apple and appleauth.find_key(
                target.get("transporter_key_id")) and target.get("issuer_id"):
            # No runner-supplied token: mint one from the local API key. It never leaves this process.
            self.minter = appleauth.Minter(target["transporter_key_id"], target["issuer_id"])
            self._token = ""
        else:
            raise StoreError("案件に紐づくストア認証を既存の認証ランナーから渡すか、"
                             f"{appleauth.KEY_ID_ENV}・{appleauth.ISSUER_ENV}・{appleauth.KEY_CONTENT_ENV} を環境変数で渡すか、"
                             f"APIキー(AuthKey_<キーID>.p8)を {appleauth.KEY_PATH_ENV} で指定してください。")

    @property
    def token(self):
        if self.minter:
            try:
                return self.minter.token()
            except appleauth.AuthError as exc:
                raise StoreError(str(exc)) from None
        return self._token

    def request(self, path, method="GET", data=None, params=None, *, media=None):
        try:
            return self._request(path, method, data, params, media=media)
        except StoreError as exc:
            # A 401 was refused before anything ran: a token made here is made again once and the call repeated.
            if exc.status != 401 or not hasattr(self.minter, "invalidate"):
                raise
            self.minter.invalidate()
            return self._request(path, method, data, params, media=media)

    def _request(self, path, method="GET", data=None, params=None, *, media=None):
        url = path if path.startswith("https://") else self.base + path
        parsed = urlparse(url)
        if (parsed.scheme != "https" or parsed.netloc != urlparse(self.base).netloc
                or parsed.username or parsed.password or parsed.fragment):
            raise StoreError("ストアAPIの応答に予定外の接続先が含まれています。")
        if params:
            url += "?" + urlencode(params)
        body = json.dumps(data).encode() if data is not None else None
        content_type = "application/json"
        timeout = 30
        if media:
            source, content_type = media
            body = source.read_bytes()
            # 120 seconds plus one second per 256 KiB (a slow line), at most an hour.
            timeout = min(3600, 120 + len(body) // (256 * 1024))
        request = Request(url, body, {"Authorization": "Bearer " + self.token, "Content-Type": content_type},
                          method=method)
        try:
            with self.opener.open(request, timeout=timeout) as response:
                payload = response.read(8 * 1024 * 1024)
                return json.loads(payload) if payload else {}
        except HTTPError as exc:
            raise StoreError(f"ストアAPIのHTTP {exc.code}。管理画面で登録・権限・状態を確認してください。",
                             method != "GET" and exc.code >= 500, exc.code) from None
        except (URLError, OSError, ValueError, HTTPException):
            raise StoreError("ストアとの通信結果を確認できません。再照会してください。",
                             method != "GET") from None

    def elements(self, path, params=None):
        for response in self.pages(path, params):
            yield from response["data"]

    def pages(self, path, params=None):
        seen = set()
        while path:
            if path in seen or len(seen) >= 30:
                raise StoreError("ストアAPIのページをすべて取得できません。")
            seen.add(path)
            response = self.request(path, params=params)
            yield response
            path, params = response.get("links", {}).get("next"), None


def ref(kind, value):
    return {"data": {"type": kind, "id": value}}


def object_data(kind, **fields):
    return {"data": {"type": kind, **fields}}


def get_one(items, message):
    items = list(items)
    if len(items) != 1:
        raise StoreError(message)
    return items[0]


REVIEW_CONTACT_ENV = {
    "contactFirstName": "LAUNCHTOWER_REVIEW_CONTACT_FIRST_NAME",
    "contactLastName": "LAUNCHTOWER_REVIEW_CONTACT_LAST_NAME",
    "contactPhone": "LAUNCHTOWER_REVIEW_CONTACT_PHONE",
    "contactEmail": "LAUNCHTOWER_REVIEW_CONTACT_EMAIL",
}


def review_contact_from_env():
    contact = {field: envnames.get(variable).strip() for field, variable in REVIEW_CONTACT_ENV.items()}
    if any(not value or not value.isprintable() or value.startswith("op://") for value in contact.values()):
        raise StoreError("審査連絡先4項目を認証ランナー経由で環境変数に渡してください。")
    if not re.fullmatch(r"\+[1-9][0-9]{1,14}", contact["contactPhone"]):
        raise StoreError("審査連絡先の電話番号はプラス記号と国番号を含む形式で入力してください。")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+", contact["contactEmail"]):
        raise StoreError("審査連絡先のメールアドレスの形式を確認してください。")
    return contact


REVIEW_SIGNIN_ENV = {
    "demoAccountName": "LAUNCHTOWER_REVIEW_SIGNIN_NAME",
    "demoAccountPassword": "LAUNCHTOWER_REVIEW_SIGNIN_PASSWORD",
}
REVIEW_SIGNIN_LIMIT = 500


def review_signin_from_env():
    """The review sign-in for App Review, read from the environment only. The values never reach an error message."""
    signin = {field: envnames.get(variable) for field, variable in REVIEW_SIGNIN_ENV.items()}
    if any(not value.strip() or not value.isprintable() or value.strip().startswith("op://") or len(value) > REVIEW_SIGNIN_LIMIT
           for value in signin.values()):
        raise StoreError("審査用アカウントのユーザー名とパスワードを認証ランナー経由で環境変数に渡してください。")
    return signin


REVIEW_NOTES_FILE = "review_information/notes.txt"
REVIEW_NOTES_LIMIT = 4000


def review_notes_from_pack(release):
    """App Review notes are version-wide, so they live beside the locale folders of the listing."""
    path = Path(release["metadata"]) / REVIEW_NOTES_FILE
    if not path.is_file():
        raise StoreError(f"審査メモの原稿 {REVIEW_NOTES_FILE} を掲載原稿フォルダに用意してください。")
    notes = path.read_text().strip()
    if not notes:
        raise StoreError("審査メモの原稿が空です。")
    if len(notes) > REVIEW_NOTES_LIMIT:
        raise StoreError(f"審査メモは{REVIEW_NOTES_LIMIT}文字以内にしてください。")
    return notes


RELEASE_TYPES = {"manual": "MANUAL", "automatic": "AFTER_APPROVAL"}
DECLARATIONS_FILE = "apple_declarations.json"


def apple_declarations_from_pack(release):
    """The owner's answers for the questionnaires the API can set, kept beside the listing text."""
    path = Path(release["metadata"]) / DECLARATIONS_FILE
    if not path.is_file():
        raise StoreError(f"申告の回答 {DECLARATIONS_FILE} を掲載原稿フォルダに用意してください。")
    try:
        data = json.loads(path.read_text())
    except ValueError:
        raise StoreError(f"{DECLARATIONS_FILE} をJSONとして読めません。") from None
    age = data.get("ageRating") if isinstance(data, dict) else None
    if not isinstance(age, dict) or not age or not all(
            re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", key) and (value is None or isinstance(value, (str, bool)))
            for key, value in age.items()):
        raise StoreError("ageRating に年齢制限の回答(項目名と値)を入れてください。")
    if not isinstance(data.get("usesNonExemptEncryption"), bool):
        raise StoreError("usesNonExemptEncryption に true か false を入れてください。")
    answers = {"ageRating": age, "usesNonExemptEncryption": data["usesNonExemptEncryption"]}
    if "baseTerritory" in data:
        if not isinstance(data["baseTerritory"], str) or not re.fullmatch(r"[A-Z]{3}", data["baseTerritory"]):
            raise StoreError("baseTerritory には JPN のような3文字の地域IDを入れてください。")
        answers["baseTerritory"] = data["baseTerritory"]
    if "copyright" in data:
        if not isinstance(data["copyright"], str) or not data["copyright"].strip() or len(data["copyright"]) > 200:
            raise StoreError("copyright には200文字以内の文字列を入れてください。")
        answers["copyright"] = data["copyright"].strip()
    return answers


def apple_storefront(app, bundle, platform, region):
    query = urlencode({"id": app, "country": region.lower(),
                       "entity": "macSoftware" if platform == "macos" else "software"})
    request = Request("https://itunes.apple.com/lookup?" + query)
    try:
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            rows = json.loads(response.read(1024 * 1024))["results"]
        if not isinstance(rows, list):
            raise ValueError()
        kind = "mac-software" if platform == "macos" else "software"
        matches = [row for row in rows if str(row.get("trackId")) == app
                   and row.get("bundleId") == bundle and row.get("kind") == kind]
        if not matches:
            return {"region": region, "state": "not_observed"}
        row = get_one(matches, f"{region} の公開情報を一意に特定できません。")
        version = row["version"]
        url = urlparse(row["trackViewUrl"])
        parts = url.path.split("/")
        if (not isinstance(version, str) or not version
                or (url.scheme, url.netloc) != ("https", "apps.apple.com")
                or parts[1:3] != [region.lower(), "app"] or parts[-1] != "id" + app):
            raise ValueError()
    except HTTPError as exc:
        raise StoreError(f"{region} のApp Store公開情報がHTTP {exc.code}を返しました。時間をおいて再照会してください。",
                         status=exc.code) from None
    except StoreError:
        raise
    except (URLError, OSError, ValueError, KeyError, TypeError, AttributeError, HTTPException):
        raise StoreError(f"{region} のApp Store公開情報を照合できません。再照会してください。") from None
    return {"region": region, "state": "observed", "version": version, "url": row["trackViewUrl"]}


class Apple:
    def __init__(self, target):
        if not target.get("store_id"):
            raise StoreError("App Store ConnectのアプリIDを登録してください。")
        self.target = target
        self.client = Client("https://api.appstoreconnect.apple.com", target)
        self.app = target["store_id"]

    def status(self, release):
        self.check_app()
        platform = "MAC_OS" if self.target["platform"] == "macos" else "IOS"
        path = f"/v1/apps/{self.app}/appStoreVersions"
        versions = list(self.client.elements(path, {"filter[platform]": platform,
                                                   "filter[versionString]": release["version"]}))
        if not versions:
            return {"state": "registration_required", "app": self.app, "platform": platform}
        version = get_one((item for item in versions if item["attributes"].get("platform") == platform
                           and item["attributes"].get("versionString") == release["version"]),
                          "対象版のストアレコードを一意に照合できません。")
        version_id = version["id"]
        attrs = version["attributes"]
        build = self.client.request(f"/v1/appStoreVersions/{version_id}/build")["data"]
        build_number = build["attributes"]["version"] if build else None
        return {"state": attrs.get("appVersionState") or attrs.get("appStoreState"),
                "app": self.app, "platform": platform, "version_id": version_id,
                "build": build_number, "build_state": build["attributes"].get("processingState") if build else None,
                "build_id": build["id"] if build else None, "release_type": attrs.get("releaseType")}

    def available_build(self, release, platform):
        rows = self.client.elements("/v1/builds", {"filter[app]": self.app, "filter[version]": release["build"]})
        matches = []
        for row in rows:
            if row["attributes"].get("version") != release["build"]:
                continue
            train = self.client.request(f"/v1/builds/{row['id']}/preReleaseVersion")["data"]["attributes"]
            if (train.get("version"), train.get("platform")) == (release["version"], platform):
                matches.append(row)
        return get_one(matches, "対象版のビルドを一意に特定できません。") if matches else None

    def check_app(self):
        app = self.client.request(f"/v1/apps/{self.app}")["data"]
        if app["id"] != self.app or app["attributes"]["bundleId"] != self.target["bundle"]:
            raise StoreError("App Store ConnectのアプリとBundle IDが一致しません。")

    def configured_territories(self):
        availability = self.client.request(f"/v1/apps/{self.app}/appAvailabilityV2")["data"]
        identifier = availability["id"]
        if availability["type"] != "appAvailabilities" or not re.fullmatch(r"[A-Za-z0-9_-]+", identifier):
            raise StoreError("App Store Connectの配信地域設定を照合できません。")
        rows = self.client.elements(f"/v2/appAvailabilities/{identifier}/territoryAvailabilities", {
            "include": "territory", "fields[territoryAvailabilities]": "available,territory", "limit": 200,
        })
        territories = {}
        for row in rows:
            territory = row["relationships"]["territory"]["data"]
            code, available = territory["id"], row["attributes"]["available"]
            if (row["type"] != "territoryAvailabilities" or territory["type"] != "territories"
                    or not re.fullmatch(r"[A-Z]{3}", code) or type(available) is not bool or code in territories):
                raise StoreError("App Store Connectの配信地域を一意に照合できません。")
            territories[code] = available
        if not territories:
            raise StoreError("App Store Connectの配信地域を取得できません。")
        return sorted(code for code, available in territories.items() if available)

    def price_schedule(self, territories):
        problem = "App Store Connectの配信地域と価格を読み戻せません。管理画面で照合してください。"
        try:
            schedule = self.client.request(f"/v1/apps/{self.app}/appPriceSchedule",
                                           params={"include": "baseTerritory"})["data"]
            identifier = schedule["id"]
            base = schedule["relationships"]["baseTerritory"]["data"]
            if (schedule["type"] != "appPriceSchedules" or not re.fullmatch(r"[A-Za-z0-9_-]+", identifier)
                    or base["type"] != "territories" or not re.fullmatch(r"[A-Z]{3}", base["id"])):
                raise ValueError()
            required = {*territories, base["id"]}
            params = {"include": "appPricePoint,territory", "fields[appPricePoints]": "customerPrice",
                      "fields[territories]": "currency", "limit": 200}
            prices = []
            for group in ("manualPrices", "automaticPrices"):
                for page in self.client.pages(f"/v1/appPriceSchedules/{identifier}/{group}", params):
                    included = {(item["type"], item["id"]): item["attributes"] for item in page.get("included", [])}
                    for item in page["data"]:
                        rel = item["relationships"]
                        territory = rel["territory"]["data"]
                        if item["type"] != "appPrices" or territory["type"] != "territories":
                            raise ValueError()
                        code = territory["id"]
                        if code not in required:
                            continue
                        point = rel["appPricePoint"]["data"]
                        amount = included[("appPricePoints", point["id"])]["customerPrice"]
                        currency = included[("territories", code)]["currency"]
                        if (point["type"] != "appPricePoints" or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", amount)
                                or not re.fullmatch(r"[A-Z]{3}", currency)):
                            raise ValueError()
                        attrs = item["attributes"]
                        prices.append({"territory": code, "currency": currency, "price": amount,
                                       "start": attrs["startDate"], "end": attrs["endDate"], "source": group})
            if not territories or {item["territory"] for item in prices} != required:
                raise ValueError()
            return {"base_territory": base["id"], "prices": sorted(prices, key=lambda item: json.dumps(item, sort_keys=True))}
        except StoreError:
            raise
        except (TypeError, KeyError, AttributeError, ValueError):
            raise StoreError(problem) from None

    def test_status(self, release):
        self.check_app()
        build = self.available_build(release, "IOS")
        if not build:
            return {"state": "not_observed"}
        attributes = build["attributes"]
        processing = attributes.get("processingState")
        if processing != "VALID":
            return {"state": processing or "unknown", "build": release["build"]}
        detail = self.client.request(f"/v1/builds/{build['id']}/buildBetaDetail")["data"]["attributes"]
        return {"state": detail.get("internalBuildState") or "unknown",
                "external_state": detail.get("externalBuildState"), "build": release["build"]}

    def is_published(self, release, remote):
        return (remote["state"] in {"READY_FOR_SALE", "READY_FOR_DISTRIBUTION"}
                and remote.get("build") == release["build"])

    def public_storefront(self, region):
        return apple_storefront(self.app, self.target["bundle"], self.target["platform"], region)

    def transporter(self, path):
        if not self.target.get("provider"):
            raise StoreError("ビルドの投入には、Transporterの配信プロバイダの登録が必要です。")
        issuer = self.target.get("issuer_id")
        key = self.target.get("transporter_key_id")
        try:
            segment = self.client.token.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
            if not issuer or not key or claims.get("iss") != issuer:
                raise ValueError()
        except (AttributeError, IndexError, ValueError, binascii.Error):
            raise StoreError("認証済みApp Store ConnectのチームとTransporterのIssuerを照合してください。") from None
        return ["xcrun", "iTMSTransporter", "-m", "upload", "-assetFile", str(path), "-apiIssuer", issuer,
                "-apiKey", key, "-asc_provider", self.target["provider"], "-v", "critical"]

    def bind_build(self, version, build):
        self.client.request(f"/v1/appStoreVersions/{version}/relationships/build", "PATCH", ref("builds", build))

    def localizations(self, version_id):
        return {row["attributes"]["locale"]: row for row in self.client.elements(
            f"/v1/appStoreVersions/{version_id}/appStoreVersionLocalizations")}

    def sync_draft(self, release, images):
        from apple_assets import sync

        remote = self.status(release)
        if remote["state"] not in EDITABLE:
            raise StoreError("App Store Connectで対象版の編集可能な下書きを確認してください。")
        localizations = self.localizations(remote["version_id"])
        changes = {}
        for locale in self.target["locales"]:
            folder = Path(release["metadata"]) / locale
            fields = {"description": "description", "keywords": "keywords", "support_url": "supportUrl",
                      "marketing_url": "marketingUrl", "promotional_text": "promotionalText", "release_notes": "whatsNew"}
            changes[locale] = {field: (folder / (file + ".txt")).read_text().strip()
                               for file, field in fields.items() if (folder / (file + ".txt")).is_file()}
            if not all(changes[locale].get(field) for field in ("description", "keywords", "supportUrl")):
                raise StoreError(f"{locale} の説明文・キーワード・サポートURLの原稿を確認してください。")
        # Languages are added only after every language's copy was found complete.
        for locale in sorted(changes.keys() - localizations.keys()):
            self.client.request("/v1/appStoreVersionLocalizations", "POST", object_data(
                "appStoreVersionLocalizations",
                attributes={"locale": locale, **{field: value for field, value in changes[locale].items() if value}},
                relationships={"appStoreVersion": ref("appStoreVersions", remote["version_id"])}))
        if changes.keys() - localizations.keys():
            localizations = self.localizations(remote["version_id"])
            if missing := sorted(changes.keys() - localizations.keys()):
                raise StoreError(f"App Store Connectに追加した掲載言語を読み戻せません: {', '.join(missing)}")
        sync(self.client, self.app, {locale: row["id"] for locale, row in localizations.items()}, self.target, images)
        for locale, fields in changes.items():
            row = localizations[locale]
            patch = {key: value for key, value in fields.items() if (row["attributes"].get(key) or "") != value}
            if patch:
                self.client.request(f"/v1/appStoreVersionLocalizations/{row['id']}", "PATCH",
                                    object_data("appStoreVersionLocalizations", id=row["id"], attributes=patch))
        actual = self.localizations(remote["version_id"])
        if any((actual[locale]["attributes"].get(key) or "") != value
               for locale, fields in changes.items() for key, value in fields.items()):
            raise StoreError("App Store Connectから読み戻した掲載原稿が一致しません。")
        return {"state": "draft_verified", "localizations": sorted(changes), "screenshots": len(images)}

    def sync_review_details(self, release, attributes, state, label, secret=()):
        """Write App Review fields on the version draft and read them back. Only changed fields are sent.
        A `secret` field is never requested or compared: it is sent each time and its read-back is not claimed."""
        secret = {key: attributes[key] for key in secret if key in attributes}
        attributes = {key: value for key, value in attributes.items() if key not in secret}
        remote = self.status(release)
        if (remote.get("state") not in EDITABLE or remote.get("build") != release["build"]
                or remote.get("build_state") != "VALID"):
            raise StoreError("App Store Connectで対象版と有効なビルドの下書きを確認してください。")
        version_id = remote["version_id"]
        path = f"/v1/appStoreVersions/{version_id}/appStoreReviewDetail"
        kind = "appStoreReviewDetails"
        fields = {f"fields[{kind}]": ",".join(attributes)}
        previous = self.client.request(path, params=fields)["data"]
        if previous is None:
            self.client.request(f"/v1/{kind}", "POST", object_data(
                kind, attributes={**attributes, **secret},
                relationships={"appStoreVersion": ref("appStoreVersions", version_id)}))
        else:
            patch = {**{key: value for key, value in attributes.items() if previous["attributes"].get(key) != value},
                     **secret}
            if not patch:
                return {"state": state}
            self.client.request(f"/v1/{kind}/{previous['id']}", "PATCH",
                                object_data(kind, id=previous["id"], attributes=patch))
        actual = self.client.request(path, params=fields)["data"]
        if not actual or any(actual["attributes"].get(key) != value for key, value in attributes.items()):
            raise StoreError(f"App Store Connectから読み戻した{label}が一致しません。")
        return {"state": state}

    def review_details_present(self, release, fields, signin=False):
        """Whether these App Review fields already hold a value in the store (typed there by the person). Only that is
        returned, never a value. The password is not asked for, so a sign-in is judged by the flag and the user name."""
        wanted = [field for field in fields if field != "demoAccountPassword"] + (["demoAccountRequired"] if signin else [])
        data = self.client.request(f"/v1/appStoreVersions/{self.require_draft(release)['version_id']}/appStoreReviewDetail",
                                   params={"fields[appStoreReviewDetails]": ",".join(wanted)})["data"]
        return bool(data) and all(data["attributes"].get(field) for field in wanted)

    def sync_review_contact(self, release, contact):
        return self.sync_review_details(release, contact, "review_contact_verified", "審査連絡先")

    def sync_review_signin(self, release, required, signin=None):
        """Say whether review needs a sign-in and, when it does, save the review account on the version draft.
        The user name is read back. The password is sent and not read back, so the result says so."""
        if not required:
            return self.sync_review_details(release, {"demoAccountRequired": False}, "review_signin_not_required",
                                            "審査用ログインの要否")
        result = self.sync_review_details(release, {"demoAccountRequired": True, **signin}, "review_signin_saved",
                                          "審査用アカウント", secret=("demoAccountPassword",))
        return {**result, "password": "sent_not_read_back"}

    def sync_review_notes(self, release, notes):
        return self.sync_review_details(release, {"notes": notes}, "review_notes_verified", "審査メモ")

    def editable_app_info(self):
        infos = list(self.client.elements(f"/v1/apps/{self.app}/appInfos"))
        editable = [row for row in infos if (row["attributes"].get("state") or row["attributes"].get("appStoreState"))
                    in EDITABLE]
        return get_one(editable, "App Store Connectで編集可能なアプリ情報を一意に特定できません。")

    def require_draft(self, release):
        remote = self.status(release)
        if remote.get("state") not in EDITABLE:
            raise StoreError("App Store Connectで対象版の編集可能な下書きを確認してください。")
        return remote

    def sync_app_info(self, release, texts):
        """Set the name, subtitle and privacy policy URL of each listing language on the editable app info and read
        them back. `texts` is {locale: {name, subtitle, privacyPolicyUrl}}; a language Apple does not have yet is added."""
        self.require_draft(release)
        info = self.editable_app_info()
        path = f"/v1/appInfos/{info['id']}/appInfoLocalizations"
        kind = "appInfoLocalizations"
        rows = {row["attributes"]["locale"]: row for row in self.client.elements(path)}
        changed = []
        for locale, fields in texts.items():
            row = rows.get(locale)
            if row is None:
                if "name" not in fields:
                    raise StoreError(f"{locale} のアプリ名の原稿(name.txt)を書いてください。新しい掲載言語には名前が必要です。")
                self.client.request(f"/v1/{kind}", "POST", object_data(
                    kind, attributes={"locale": locale, **fields}, relationships={"appInfo": ref("appInfos", info["id"])}))
                changed.append(locale)
                continue
            patch = {key: value for key, value in fields.items() if row["attributes"].get(key) != value}
            if patch:
                self.client.request(f"/v1/{kind}/{row['id']}", "PATCH", object_data(kind, id=row["id"], attributes=patch))
                changed.append(locale)
        if not changed:
            return {"state": "app_info_verified"}
        actual = {row["attributes"]["locale"]: row["attributes"] for row in self.client.elements(path)}
        if any(actual.get(locale, {}).get(key) != value for locale, fields in texts.items() for key, value in fields.items()):
            raise StoreError("App Store Connectから読み戻したアプリ名・サブタイトル・プライバシーポリシーURLが一致しません。")
        return {"state": "app_info_verified", "changed": sorted(changed)}

    def sync_categories(self, release, primary, secondary=None):
        """Set the primary (and secondary) category on the editable app info. The IDs are checked against the
        categories Apple lists for this platform, so nothing is sent that the store does not offer."""
        remote = self.require_draft(release)
        offered = {row["id"] for row in self.client.elements(
            "/v1/appCategories", {"filter[platforms]": remote["platform"], "exists[parent]": "false", "limit": 200})}
        wanted = {"primaryCategory": primary, **({"secondaryCategory": secondary} if secondary else {})}
        unknown = sorted(set(wanted.values()) - offered)
        if unknown or primary == secondary:
            raise StoreError("カテゴリのIDを確認してください。App Store Connectが示す一覧にないか、2つが同じです: "
                             + ", ".join(unknown or [primary]))
        info = self.editable_app_info()

        def current():
            found = {}
            for name in wanted:
                data = self.client.request(f"/v1/appInfos/{info['id']}/{name}")["data"]
                found[name] = data["id"] if data else None
            return found

        if current() == wanted:
            return {"state": "categories_verified"}
        self.client.request(f"/v1/appInfos/{info['id']}", "PATCH", object_data(
            "appInfos", id=info["id"], relationships={name: ref("appCategories", value) for name, value in wanted.items()}))
        if current() != wanted:
            raise StoreError("App Store Connectから読み戻したカテゴリが一致しません。")
        return {"state": "categories_verified", "changed": sorted(wanted)}

    def sync_content_rights(self, release, uses_third_party):
        """Answer whether the app contains, shows or accesses third-party content, and read the answer back."""
        self.require_draft(release)
        wanted = "USES_THIRD_PARTY_CONTENT" if uses_third_party else "DOES_NOT_USE_THIRD_PARTY_CONTENT"
        path, fields = f"/v1/apps/{self.app}", {"fields[apps]": "contentRightsDeclaration"}
        if self.client.request(path, params=fields)["data"]["attributes"].get("contentRightsDeclaration") == wanted:
            return {"state": "content_rights_verified"}
        self.client.request(path, "PATCH", object_data("apps", id=self.app, attributes={"contentRightsDeclaration": wanted}))
        if self.client.request(path, params=fields)["data"]["attributes"].get("contentRightsDeclaration") != wanted:
            raise StoreError("App Store Connectから読み戻した第三者コンテンツの申告が一致しません。")
        return {"state": "content_rights_verified", "changed": ["contentRightsDeclaration"]}

    def create_version(self, release):
        """Create the App Store version record when the app has none, with the release method set."""
        remote = self.status(release)
        if remote["state"] != "registration_required":
            return {"state": "version_verified"}
        expected = RELEASE_TYPES.get(release.get("publication"))
        if not expected:
            raise StoreError("公開方式(manual か automatic)を決めてから版を作成してください。")
        self.client.request("/v1/appStoreVersions", "POST", object_data(
            "appStoreVersions", attributes={"platform": remote["platform"], "versionString": release["version"],
                                            "releaseType": expected},
            relationships={"app": ref("apps", self.app)}))
        actual = self.status(release)
        if actual.get("state") != "PREPARE_FOR_SUBMISSION" or actual.get("release_type") != expected:
            raise StoreError("App Store Connectから読み戻した版の状態が一致しません。")
        return {"state": "version_created"}

    def sync_version_terms(self, release, copyright=None):
        """Set the release method (and copyright when given) on the editable version draft."""
        remote = self.status(release)
        if remote.get("state") not in EDITABLE:
            raise StoreError("App Store Connectで対象版の編集可能な下書きを確認してください。")
        expected = RELEASE_TYPES.get(release.get("publication"))
        if not expected:
            raise StoreError("公開方式(manual か automatic)を決めてください。")
        wanted = {"releaseType": expected, **({"copyright": copyright} if copyright else {})}
        path = f"/v1/appStoreVersions/{remote['version_id']}"
        current = self.client.request(path)["data"]["attributes"]
        patch = {key: value for key, value in wanted.items() if current.get(key) != value}
        if not patch:
            return {"state": "version_terms_verified"}
        self.client.request(path, "PATCH", object_data("appStoreVersions", id=remote["version_id"], attributes=patch))
        actual = self.client.request(path)["data"]["attributes"]
        if any(actual.get(key) != value for key, value in wanted.items()):
            raise StoreError("App Store Connectから読み戻した公開方式・著作権が一致しません。")
        return {"state": "version_terms_verified", "changed": sorted(patch)}

    def price_state(self):
        """(base territory, the manual price amounts) of the app's price schedule; (None, None) if unset."""
        try:
            schedule = self.client.request(f"/v1/apps/{self.app}/appPriceSchedule", params={"include": "baseTerritory"})["data"]
        except StoreError as exc:
            if exc.status == 404:
                return None, None
            raise
        if not schedule:
            return None, None
        base = ((schedule.get("relationships") or {}).get("baseTerritory", {}).get("data") or {}).get("id")
        amounts = []
        params = {"include": "appPricePoint", "fields[appPricePoints]": "customerPrice", "limit": 200}
        for page in self.client.pages(f"/v1/appPriceSchedules/{schedule['id']}/manualPrices", params):
            included = {(item["type"], item["id"]): item["attributes"] for item in page.get("included", [])}
            for item in page["data"]:
                point = item["relationships"]["appPricePoint"]["data"]
                amounts.append(float(included[("appPricePoints", point["id"])]["customerPrice"]))
        return base, amounts

    def free_price_state(self):
        """(base territory, whether every manual price is free); (None, None) if unset."""
        base, amounts = self.price_state()
        return base, (all(amount == 0 for amount in amounts) if amounts else None)

    def require_price_draft(self, release):
        if self.status(release).get("state") not in EDITABLE:
            raise StoreError("App Store Connectで対象版の編集可能な下書きを確認してください。")

    def create_price_schedule(self, territory, point):
        temporary = "${price-0}"
        self.client.request("/v1/appPriceSchedules", "POST", {
            "data": {"type": "appPriceSchedules", "attributes": {},
                     "relationships": {"app": ref("apps", self.app), "baseTerritory": ref("territories", territory),
                                       "manualPrices": {"data": [{"type": "appPrices", "id": temporary}]}}},
            "included": [{"type": "appPrices", "id": temporary, "attributes": {"startDate": None},
                          "relationships": {"appPricePoint": ref("appPricePoints", point["id"])}}]})

    def sync_free_price(self, release, base_territory=None):
        """Make the app free. A priced app is never overwritten; that decision stays with the owner."""
        if str(release.get("price") or "").strip().lower() != "free":
            raise StoreError("無料以外の価格は、ここでは扱いません。")
        self.require_price_draft(release)
        base, free = self.free_price_state()
        if free:
            return {"state": "price_verified"}
        if free is False:
            raise StoreError("既存の価格が無料ではありません。有料から無料への変更は公式画面で確認してください。")
        territory = base or base_territory
        if not territory or not re.fullmatch(r"[A-Z]{3}", territory):
            raise StoreError("基準地域(3文字の地域ID)を apple_declarations.json の baseTerritory に入れてください。")
        points = [row for row in self.client.elements(f"/v1/apps/{self.app}/appPricePoints", {
            "filter[territory]": territory, "fields[appPricePoints]": "customerPrice", "limit": 200})
            if float(row["attributes"]["customerPrice"]) == 0]
        self.create_price_schedule(territory, get_one(points, f"{territory} の無料の価格ポイントを一意に特定できません。"))
        base, free = self.free_price_state()
        if free is not True or base != territory:
            raise StoreError("App Store Connectから読み戻した価格が無料になっていません。")
        return {"state": "price_verified", "base_territory": territory}

    def sync_paid_price(self, release, territory):
        """Set the first price of an app that has no price schedule yet. An existing price is never changed.
        The amount must be one of Apple's price points for the territory, in that territory's currency."""
        currency, _, text = str(release.get("price") or "").partition(" ")
        if not re.fullmatch(r"[A-Z]{3}", currency) or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", text) or not float(text):
            raise StoreError("価格は JPY 500 のように、通貨コードと金額で指定してください。")
        if not territory or not re.fullmatch(r"[A-Z]{3}", territory):
            raise StoreError("基準の国(3文字の地域ID)が未定です。")
        amount = float(text)
        self.require_price_draft(release)
        points, currencies = [], set()
        for page in self.client.pages(f"/v1/apps/{self.app}/appPricePoints", {
                "filter[territory]": territory, "include": "territory", "fields[appPricePoints]": "customerPrice,territory",
                "fields[territories]": "currency", "limit": 200}):
            currencies |= {item["attributes"]["currency"] for item in page.get("included", [])
                           if item["type"] == "territories" and item["id"] == territory}
            points += [row for row in page["data"] if float(row["attributes"]["customerPrice"]) == amount]
        if currencies != {currency}:
            raise StoreError(f"{territory} の通貨を {currency} と確認できません。基準の国と通貨を確認してください。")
        base, amounts = self.price_state()
        if base is not None or amounts:
            if base == territory and amounts and all(value == amount for value in amounts):
                return {"state": "price_verified", "base_territory": territory}
            raise StoreError("すでに別の価格が設定されています。価格の変更は公式画面で確認してください。")
        self.create_price_schedule(territory, get_one(points, f"{territory} に {currency} {text} の価格ポイントがありません。"
                                                              "App Store Connectの価格一覧にある金額を指定してください。"))
        base, amounts = self.price_state()
        if base != territory or not amounts or any(value != amount for value in amounts):
            raise StoreError("App Store Connectから読み戻した価格が指定と一致しません。")
        return {"state": "price_verified", "base_territory": territory}

    def sync_age_rating(self, release, answers):
        """Set the age-rating questionnaire answers on the editable app info and read them back."""
        remote = self.status(release)
        if remote.get("state") not in EDITABLE:
            raise StoreError("App Store Connectで対象版の編集可能な下書きを確認してください。")
        info = self.editable_app_info()
        path = f"/v1/appInfos/{info['id']}/ageRatingDeclaration"
        previous = self.client.request(path)["data"]
        patch = {key: value for key, value in answers.items() if previous["attributes"].get(key) != value}
        if not patch:
            return {"state": "age_rating_verified"}
        self.client.request(f"/v1/ageRatingDeclarations/{previous['id']}", "PATCH",
                            object_data("ageRatingDeclarations", id=previous["id"], attributes=patch))
        actual = self.client.request(path)["data"]
        if any(actual["attributes"].get(key) != value for key, value in answers.items()):
            raise StoreError("App Store Connectから読み戻した年齢制限の回答が一致しません。")
        return {"state": "age_rating_verified", "changed": sorted(patch)}

    def sync_build_encryption(self, release, uses_non_exempt):
        """Answer the build's export-compliance question. Only the 'no non-exempt encryption' answer is automated."""
        if uses_non_exempt is not False:
            raise StoreError("非免除の暗号化を使う場合は、輸出コンプライアンスの書類が必要です。公式画面で申告してください。")
        remote = self.status(release)
        if remote.get("build") != release["build"] or remote.get("build_state") != "VALID" or not remote.get("build_id"):
            raise StoreError("ストアに紐づいた有効なビルドを対象版と照合してください。")
        path = f"/v1/builds/{remote['build_id']}"
        if self.client.request(path)["data"]["attributes"].get("usesNonExemptEncryption") is False:
            return {"state": "export_compliance_verified"}
        self.client.request(path, "PATCH", object_data(
            "builds", id=remote["build_id"], attributes={"usesNonExemptEncryption": False}))
        if self.client.request(path)["data"]["attributes"].get("usesNonExemptEncryption") is not False:
            raise StoreError("App Store Connectから読み戻した輸出コンプライアンスの回答が一致しません。")
        return {"state": "export_compliance_verified"}

    def review_submission_state(self, remote):
        """State of the review submission that carries this version, or None when no submission does."""
        target = ref("appStoreVersions", remote["version_id"])["data"]
        for row in self.client.elements("/v1/reviewSubmissions", {"filter[app]": self.app}):
            if row["attributes"].get("platform") != remote.get("platform"):
                continue
            items = self.client.elements(f"/v1/reviewSubmissions/{row['id']}/items", {"include": "appStoreVersion"})
            if any(item.get("relationships", {}).get("appStoreVersion", {}).get("data") == target for item in items):
                return row["attributes"].get("state")
        return None

    def review_draft(self, remote, create=False):
        rows = list(self.client.elements("/v1/reviewSubmissions", {"filter[app]": self.app}))
        for row in rows:
            if (row["attributes"].get("state") == "UNRESOLVED_ISSUES" and row["attributes"].get("platform") == remote["platform"]
                    and self.submission_item(row["id"], remote["version_id"])):
                return self.returned_draft(row["id"], remote, create)
        candidates = [
            row for row in rows if row["attributes"].get("state") == "READY_FOR_REVIEW"
            and row["attributes"].get("platform") == remote["platform"]
        ]
        if not candidates and create:
            row = self.client.request("/v1/reviewSubmissions", "POST", object_data(
                "reviewSubmissions", attributes={"platform": remote["platform"]},
                relationships={"app": ref("apps", self.app)}))["data"]
            candidates = [row]
        candidate = get_one(candidates, "対象プラットフォームの審査下書きを一意に特定できません。")
        submission = candidate["id"]
        items = list(self.client.elements(f"/v1/reviewSubmissions/{submission}/items",
                                          {"include": "appStoreVersion"}))
        if not items and create:
            self.client.request("/v1/reviewSubmissionItems", "POST", object_data(
                "reviewSubmissionItems", relationships={"reviewSubmission": ref("reviewSubmissions", submission),
                                                       "appStoreVersion": ref("appStoreVersions", remote["version_id"])}))
            items = list(self.client.elements(f"/v1/reviewSubmissions/{submission}/items", {"include": "appStoreVersion"}))
        item = get_one(items, "審査下書きに対象版以外の項目があります。公式画面で内容を確認してください。")
        if item.get("relationships", {}).get("appStoreVersion", {}).get("data") != ref("appStoreVersions", remote["version_id"])["data"]:
            raise StoreError("審査下書きに含まれるアプリの版が一致しません。")
        return submission

    def submission_items(self, submission):
        """The items still in a submission. A removed item stays listed but is not sent."""
        return [item for item in self.client.elements(f"/v1/reviewSubmissions/{submission}/items", {"include": "appStoreVersion"})
                if (item.get("attributes") or {}).get("state") != "REMOVED"]

    def submission_item(self, submission, version_id):
        target = ref("appStoreVersions", version_id)["data"]
        return next((item for item in self.submission_items(submission)
                     if item.get("relationships", {}).get("appStoreVersion", {}).get("data") == target), None)

    def returned_draft(self, submission, remote, resolve):
        """The submission App Review returned, ready to be sent again. A version stays in that same submission: a new one
        cannot take it. `resolve` marks the rejected item as dealt with (the page's Add for Review); it sends nothing."""
        manual = "App Store Connectの View App Review Issues & Messages で対象の提出の Resolve を開き、Edit のあと Add for Review を選んでください。"
        item = get_one(self.submission_items(submission), "差し戻された提出に対象版以外の項目があります。公式画面で内容を確認してください。")
        state = (item.get("attributes") or {}).get("state")
        if state == "REJECTED" and not resolve:
            raise StoreError("差し戻された項目がまだ再提出の準備になっていません。review-draft を実行してから確認票を作り直してください。")
        if state == "REJECTED":
            try:
                self.client.request(f"/v1/reviewSubmissionItems/{item['id']}", "PATCH", object_data(
                    "reviewSubmissionItems", id=item["id"], attributes={"resolved": True}))
            except StoreError as exc:
                raise StoreError(f"差し戻された項目を再提出の準備に戻せませんでした。{exc} {manual}", exc.uncertain, exc.status) from None
            state = ((self.submission_item(submission, remote["version_id"]) or {}).get("attributes") or {}).get("state")
        if state != "READY_FOR_REVIEW":
            raise StoreError(f"差し戻された項目の状態が {state} のままです。{manual}")
        return submission

    def submission_outcome(self, operation, version_id):
        """Where the submission an earlier request named stands now: `draft` (it was not sent), `sent`, `rejected`, `ended`
        (withdrawn or finished), or None when that cannot be told."""
        submission = operation.get("submission_id")
        if not isinstance(submission, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", submission):
            return None
        row = self.client.request(f"/v1/reviewSubmissions/{submission}")["data"]
        if row["id"] != submission:
            return None
        state = row["attributes"].get("state")
        if state in {"WAITING_FOR_REVIEW", "IN_REVIEW"}:
            return "sent"
        if state in {"CANCELING", "COMPLETING", "COMPLETE"}:
            return "ended"
        item = ((self.submission_item(submission, version_id) or {}).get("attributes") or {}).get("state")
        if state == "UNRESOLVED_ISSUES" and item == "REJECTED":
            return "rejected"
        return "draft" if state in {"READY_FOR_REVIEW", "UNRESOLVED_ISSUES"} and item == "READY_FOR_REVIEW" else None

    def describe(self, action, release, remote):
        if remote.get("build") != release["build"] or remote.get("build_state") != "VALID":
            raise StoreError("ストアに紐づいた有効なビルドを対象版と照合してください。")
        expected = {"manual": "MANUAL", "automatic": "AFTER_APPROVAL"}.get(release.get("publication"))
        if not expected or remote.get("release_type") != expected:
            raise StoreError("案件とApp Store Connectで公開方式が一致していることを確認してください。")
        if action == "publish" and expected != "MANUAL":
            raise StoreError("手動公開待ちの対象版を指定してください。")
        territories = self.configured_territories()
        observed_terms = {"store_territories": territories, "store_price_schedule": self.price_schedule(territories)}
        localizations = self.localizations(remote["version_id"])
        listing = {locale: {key: row["attributes"].get(key) for key in
                            ("description", "keywords", "supportUrl", "marketingUrl", "promotionalText", "whatsNew")}
                   for locale, row in localizations.items()}
        screenshots = {}
        for locale, row in sorted(localizations.items()):
            locator = row["id"]
            placements = self.client.elements(f"/v1/appStoreVersionLocalizations/{locator}/placements",
                                              {"filter[placementType]": "APP_SCREENSHOT", "sort": "placementGroupPosition",
                                               "include": "image"})
            screenshots[locale] = [
                {"id": item["id"], "group": item["attributes"]["placementGroup"],
                 "image": item.get("relationships", {}).get("image", {}).get("data")}
                for item in placements
            ]
        if action == "submit":
            if remote["state"] not in EDITABLE | {"READY_FOR_REVIEW"}:
                raise StoreError("審査下書きの状態を確認してください。")
            effect = ("対象版の審査をリクエストします。承認後に自動公開されます。" if expected == "AFTER_APPROVAL" else
                      "対象版の審査をリクエストします。公開は別の承認操作です。")
            return {**observed_terms, "effect": effect,
                    "submission_id": self.review_draft(remote), "listing": listing, "store_screenshots": screenshots}
        if remote["state"] != "PENDING_DEVELOPER_RELEASE":
            raise StoreError("承認済みの手動公開待ちの版を確認してください。")
        return {**observed_terms, "effect": "承認済みの対象版の公開をリクエストします。", "listing": listing, "store_screenshots": screenshots}

    def apply(self, action, remote, operation):
        if action == "submit":
            identifier = operation["submission_id"]
            self.client.request(f"/v1/reviewSubmissions/{identifier}", "PATCH", object_data(
                "reviewSubmissions", id=identifier, attributes={"submitted": True}))
        else:
            self.client.request("/v1/appStoreVersionReleaseRequests", "POST", object_data(
                "appStoreVersionReleaseRequests", relationships={"appStoreVersion": ref("appStoreVersions", remote["version_id"])}))

    def reconciled(self, action, before, remote, release, operation):
        if not before.get("app") or not before.get("version_id") or (
            before["app"], before["version_id"], release["build"]
        ) != (remote.get("app"), remote.get("version_id"), remote.get("build")):
            return False
        accepted = {"WAITING_FOR_REVIEW", "IN_REVIEW", "PENDING_DEVELOPER_RELEASE", "PENDING_APPLE_RELEASE",
                    "PROCESSING_FOR_DISTRIBUTION", "READY_FOR_DISTRIBUTION", "READY_FOR_SALE"}
        if action == "publish":
            accepted -= {"WAITING_FOR_REVIEW", "IN_REVIEW", "PENDING_DEVELOPER_RELEASE"}
        if remote.get("state") not in accepted:
            return False
        if action != "submit":
            return True
        submission = operation.get("submission_id")
        if not isinstance(submission, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", submission):
            return False
        row = self.client.request(f"/v1/reviewSubmissions/{submission}")["data"]
        if (row["id"] != submission or row["attributes"].get("platform") != remote.get("platform")
                or row["attributes"].get("state") not in {"WAITING_FOR_REVIEW", "IN_REVIEW", "COMPLETING", "COMPLETE"}):
            return False
        return any(item.get("relationships", {}).get("appStoreVersion", {}).get("data")
                   == ref("appStoreVersions", remote["version_id"])["data"] for item in self.client.elements(
                       f"/v1/reviewSubmissions/{submission}/items", {"include": "appStoreVersion"}))


def play_listing(metadata, locale):
    folder = Path(metadata) / locale
    files = {"title": "name", "shortDescription": "short_description", "fullDescription": "full_description"}
    return {field: (folder / (name + ".txt")).read_text().strip() for field, name in files.items()}


def play_track_name(release):
    """The track's name in the Play API. A closed track made in Play Console has a name of its own (`play_track`); without
    one the closed track Play Console starts with is meant."""
    return release.get("play_track") or {"internal": "qa", "closed": "alpha"}.get(release["track"], release["track"])


PLAY_IMAGE_TYPES = {"phone": "phoneScreenshots", "tablet-7": "sevenInchScreenshots",
                    "tablet-10": "tenInchScreenshots", "feature": "featureGraphic", "icon": "icon"}
PLAY_RELEASE_NOTES_FILE = "release_notes.txt"
PLAY_RELEASE_NOTES_LIMIT = 500
PLAY_CONTACT_ENV = {
    "contactEmail": "LAUNCHTOWER_PLAY_CONTACT_EMAIL",
    "contactPhone": "LAUNCHTOWER_PLAY_CONTACT_PHONE",
    "contactWebsite": "LAUNCHTOWER_PLAY_CONTACT_WEBSITE",
}
PLAY_CONTACT_FORMAT = {
    "contactEmail": r"[^@\s]+@[^@\s]+", "contactPhone": r"\+?[0-9][0-9 ()-]{3,30}", "contactWebsite": r"https://[^\s]+",
}
PLAY_SAFETY_FILE = "data_safety.csv"
PLAY_SAFETY_HEADER = ["Question ID (machine readable)", "Response ID (machine readable)", "Response value",
                      "Answer requirement", "Human-friendly question label"]
PLAY_SAFETY_REQUIREMENTS = {"OPTIONAL", "REQUIRED", "MULTIPLE_CHOICE", "SINGLE_CHOICE", "MAYBE_REQUIRED"}


def play_contact_from_env():
    """The contact details Google Play shows to users, read from the environment only. Each one is optional here:
    a variable that is not set is left untouched on the store. No value ever reaches an error message."""
    contact = {field: envnames.get(variable).strip() for field, variable in PLAY_CONTACT_ENV.items()}
    contact = {field: value for field, value in contact.items() if value}
    for field, value in contact.items():
        if (not value.isprintable() or value.startswith("op://") or len(value) > 500
                or not re.fullmatch(PLAY_CONTACT_FORMAT[field], value)):
            raise StoreError(f"{PLAY_CONTACT_ENV[field]} の形式を確認してください。"
                             "メールはアドレス、電話は数字（+・空白・ハイフン・かっこ可）、サイトは https:// で始めます。")
    return contact


def play_release_notes(metadata, locales):
    """What's new for a Play release: release_notes.txt in each locale folder, at most 500 characters per language."""
    notes = []
    for locale in locales:
        path = Path(metadata) / locale / PLAY_RELEASE_NOTES_FILE
        text = path.read_text().strip() if path.is_file() else ""
        if len(text) > PLAY_RELEASE_NOTES_LIMIT:
            raise StoreError(f"{locale} のリリースノートは {PLAY_RELEASE_NOTES_LIMIT} 文字以内にしてください（現在 {len(text)} 文字）。")
        if text:
            notes.append({"language": locale, "text": text})
    return notes


def play_safety_labels(metadata):
    """The Data safety answers as the CSV that Play Console exports. Only its shape is checked here:
    the questions and their IDs are Google's, so the file must start from Play Console's own export or sample."""
    import csv
    import io
    path = Path(metadata) / PLAY_SAFETY_FILE
    if not path.is_file():
        raise StoreError(f"Data safety の回答 {PLAY_SAFETY_FILE} を掲載原稿フォルダに置いてください。"
                         "Play Console の App content > Data safety の Export to CSV で書き出した形式です。")
    text = path.read_text(encoding="utf-8-sig")
    if len(text.encode()) > 1024 * 1024:
        raise StoreError(f"{PLAY_SAFETY_FILE} が大きすぎます。Play Console から書き出した形式か確認してください。")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or [cell.strip() for cell in rows[0]] != PLAY_SAFETY_HEADER:
        raise StoreError(f"{PLAY_SAFETY_FILE} の見出し行が Play Console の書き出しと一致しません。")
    answered, chosen, choices = 0, set(), set()
    for number, row in enumerate(rows[1:], 2):
        if len(row) != len(PLAY_SAFETY_HEADER) or not row[0].strip():
            raise StoreError(f"{PLAY_SAFETY_FILE} の {number} 行目の列数または質問IDを確認してください。")
        question, _, value, requirement = (cell.strip() for cell in row[:4])
        if value not in {"", "TRUE", "FALSE"} or requirement not in PLAY_SAFETY_REQUIREMENTS:
            raise StoreError(f"{PLAY_SAFETY_FILE} の {number} 行目の回答（TRUE・FALSE・空欄）または必須区分を確認してください。")
        if requirement == "REQUIRED" and not value:
            raise StoreError(f"{PLAY_SAFETY_FILE} の {number} 行目は必須の質問です。TRUE か FALSE を入れてください。")
        if requirement == "SINGLE_CHOICE":
            if value == "TRUE" and question in chosen:
                raise StoreError(f"{PLAY_SAFETY_FILE} の {number} 行目: 1つだけ選ぶ質問に TRUE が複数あります。")
            choices.add(question)
            chosen.update({question} if value == "TRUE" else ())
        answered += bool(value)
    if not answered:
        raise StoreError(f"{PLAY_SAFETY_FILE} に回答がありません。")
    return text, {"rows": len(rows) - 1, "answered": answered}


PLAY_SENT = {"RELEASE_LIFECYCLE_STATE_IN_REVIEW", "RELEASE_LIFECYCLE_STATE_APPROVED_NOT_PUBLISHED",
             "RELEASE_LIFECYCLE_STATE_PUBLISHED"}
PLAY_UNSENT = {"not_observed", "RELEASE_LIFECYCLE_STATE_DRAFT", "RELEASE_LIFECYCLE_STATE_NOT_SENT_FOR_REVIEW"}


class Google:
    # Set before a submission: what to send (`plan`), and who is told the edit's ID just before it is committed.
    content = None
    committing = None

    def __init__(self, target):
        if target.get("store_id") != target["bundle"] or not target.get("provider"):
            raise StoreError("Play Consoleのアカウントとアプリの登録を照合してください。")
        self.client = Client("https://androidpublisher.googleapis.com", target)
        self.app = target["bundle"]

    def status(self, release):
        track = play_track_name(release)
        result = self.client.request(f"/androidpublisher/v3/applications/{self.app}/tracks/{track}/releases")
        versions = []
        track_builds = set()
        for item in result.get("releases", []):
            active = [str(artifact.get("versionCode")) for artifact in item.get("activeArtifacts", [])]
            if item.get("track") == track:
                track_builds.update(active)
                if release["build"] in active:
                    versions.append({"state": item["releaseLifecycleState"], "active_builds": active,
                                     "versionCode": release["build"]})
        if len(versions) > 1:
            raise StoreError("同じversionCodeが複数の配信に含まれています。Play Consoleで確認してください。")
        return {"app": self.app, "track": release["track"],
                **(versions[0] if versions else {"state": "not_observed", "other_builds": sorted(track_builds)})}

    def is_published(self, release, remote):
        return (release["track"] == "production" and remote["state"] == "RELEASE_LIFECYCLE_STATE_PUBLISHED"
                and remote.get("active_builds") == [release["build"]])

    @property
    def edits(self):
        return f"/androidpublisher/v3/applications/{self.app}/edits"

    def discard_edit(self, edit):
        """Throw an uncommitted edit away, so nothing it held was published.
        An edit Play no longer has (expired, or replaced) is already gone."""
        if not isinstance(edit, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", edit):
            raise StoreError("台帳の編集IDを確認できません。")
        try:
            self.client.request(f"{self.edits}/{edit}", "DELETE")
        except StoreError as exc:
            if exc.status not in (400, 404):
                raise

    def new_edit(self):
        return self.client.request(self.edits, "POST", {})["id"]

    def sync_contact(self, edit, contact):
        """Save the user-visible contact details on the edit and read them back. Only field names are returned."""
        if not contact:
            return []
        url = f"{self.edits}/{edit}/details"
        self.client.request(url, "PATCH", dict(contact))
        result = self.client.request(url)
        if any(result.get(field) != value for field, value in contact.items()):
            raise StoreError("Playから読み戻した連絡先が一致しません。Play ConsoleのStore settingsで確認してください。")
        return sorted(contact)

    def send_safety_labels(self, labels):
        """Write the Data safety declaration. The API returns nothing and offers no read, so nothing is read back."""
        self.client.request(f"/androidpublisher/v3/applications/{self.app}/dataSafety", "POST", {"safetyLabels": labels})
        return {"state": "sent_not_read_back"}

    def stage_edit(self, edit, release, images, locales, artifact_sha, contact=None, *, send=False):
        """Put the release on the edit and read it back. `send` makes it the track's live release once the edit is
        committed; without it the release is a draft. A production edit takes the pack's pictures in place of the ones
        the listing has, because the pack is what the person approves."""
        from builds import digest

        notes = play_release_notes(release["metadata"], locales)
        base = f"{self.edits}/{edit}"
        artifact = Path(release["artifact"])
        if digest(artifact) != artifact_sha:
            raise StoreError("AABが照合後に変更されました。")
        bundles = self.client.request(f"{base}/bundles").get("bundles", [])
        current = [item for item in bundles if str(item["versionCode"]) == release["build"]]
        if not current:
            current = [self.client.request("/upload" + base + "/bundles", "POST", params={"uploadType": "media"},
                                           media=(artifact, "application/octet-stream"))]
        bundle = get_one(current, "編集中のAABを一意に照合できません。")
        if str(bundle["versionCode"]) != release["build"] or bundle.get("sha256", "").lower() != artifact_sha:
            raise StoreError("Playが返したversionCodeまたはAABのハッシュが一致しません。")
        for locale in locales:
            listing = play_listing(release["metadata"], locale)
            url = f"{base}/listings/{locale}"
            try:
                video = self.client.request(url).get("video")
            except StoreError as exc:
                if exc.status != 404:
                    raise
                video = None
            self.client.request(url, "PUT", {**listing, "language": locale, **({"video": video} if video else {})})
            result = self.client.request(url)
            if any(result.get(key) != value for key, value in listing.items()):
                raise StoreError("Playから読み戻した原稿が一致しません。")
            for slot, image_type in PLAY_IMAGE_TYPES.items():
                expected = [row for row in images if row["locale"] == locale and row["slot"] == slot]
                if not expected:
                    continue
                endpoint = f"{base}/listings/{locale}/{image_type}"
                previous = [row.get("sha256", "").lower() for row in self.client.request(endpoint).get("images", [])]
                hashes = [row["sha256"] for row in expected]
                if previous != hashes[:len(previous)] and release["track"] == "production":
                    self.client.request(endpoint, "DELETE")
                    previous = []
                if previous != hashes[:len(previous)]:
                    raise StoreError("Playの掲載枠に異なる画像があります。差分をPlay Consoleで確認してください。")
                for image in expected[len(previous):]:
                    path = Path(image["path"])
                    if digest(path) != image["sha256"]:
                        raise StoreError("掲載画像が照合後に変更されました。")
                    self.client.request("/upload" + endpoint, "POST", params={"uploadType": "media"},
                                        media=(path, "image/png"))
                observed = [row.get("sha256", "").lower() for row in self.client.request(endpoint).get("images", [])]
                if observed != hashes:
                    raise StoreError("Playから読み戻した画像または掲載順が一致しません。")
        track = play_track_name(release)
        endpoint = f"{base}/tracks/{track}"
        try:
            value = self.client.request(endpoint)
        except StoreError as exc:
            if exc.status != 404:
                raise
            names = "、".join(row["track"] for row in self.client.request(f"{base}/tracks").get("tracks", []))
            raise StoreError(f"Playにトラック {track} がありません。あるトラック: {names or 'なし'}。"
                             "版の play_track に対象のトラック名を登録してください。") from None
        expected = {"versionCodes": [release["build"]], "name": release["version"], "status": "draft"}
        written = {**expected, **({"releaseNotes": notes} if notes else {})}

        def same(row, texts=False):
            return (all(row.get(key) == field for key, field in expected.items())
                    and (not texts or not notes or {item.get("language"): item.get("text")
                                                    for item in row.get("releaseNotes", [])}
                         == {item["language"]: item["text"] for item in notes}))

        # Our own draft of this build may be rewritten. The release that is live stays beside a draft and is replaced when
        # this one is sent. Anything else (another draft, a staged or halted rollout) is the person's and is left alone.
        others = [row for row in value.get("releases", []) if not same(row)]
        if any(row.get("status") != "completed" or release["build"] in row.get("versionCodes", []) for row in others):
            raise StoreError("Playのトラックに別の配信があります。Play Consoleで差分を確認してください。")
        if send and (len(others) > 1 or any(len(row.get("versionCodes", [])) > 1 for row in others)):
            raise StoreError("公開中の配信に複数のビルドが入っています。残すものを選ぶため、Play Consoleで配信してください。")
        if send:
            expected["status"] = written["status"] = "completed"
        if not any(same(row, True) for row in value.get("releases", [])):
            self.client.request(endpoint, "PUT", {"track": track, "releases": [written, *([] if send else others)]})
        result = self.client.request(endpoint)
        mine = [row for row in result.get("releases", []) if same(row)]
        rest = [(row.get("versionCodes"), row.get("status")) for row in result.get("releases", []) if not same(row)]
        before = [(row.get("versionCodes"), row.get("status")) for row in others]
        if result.get("track") != track or len(mine) != 1 or (rest != before if not send else any(row not in before for row in rest)):
            raise StoreError("Playのトラックに別の配信があります。Play Consoleで差分を確認してください。")
        if not same(mine[0], True):
            raise StoreError("Playから読み戻したリリースノートが一致しません。")
        saved = self.sync_contact(edit, contact)
        self.client.request(base + ":validate", "POST")
        return {"state": "uncommitted_edit_verified", "edit": edit, "track": release["track"], "versionCode": release["build"],
                "release_notes": [item["language"] for item in notes], "contact": saved}

    def plan(self, release, images, locales, artifact_sha, managed):
        """What `apply` sends, and whether managed publishing was read as on (None: not read lately)."""
        self.content = {"release": release, "images": images, "locales": locales, "artifact_sha": artifact_sha}
        self.managed = managed

    def describe(self, action, release, remote):
        if action == "submit" and self.content and release["track"] == "production" and release.get("first") is False:
            if remote["state"] not in PLAY_UNSENT:
                raise StoreError(f"Google Playの対象版は {remote['state']} です。審査中・差し戻し・公開済みの版は、Play Consoleで確認してください。")
            if remote["state"] == "not_observed" and not remote.get("other_builds"):
                raise StoreError("製品版トラックに公開中の配信がありません。初回の公開はPlay Consoleで行ってください。")
            if release.get("publication") not in ("manual", "automatic"):
                raise StoreError("審査通過後の公開方法を登録してください。")
            if release["publication"] == "manual" and not self.managed:
                raise StoreError(
                    "公開方法は手動ですが、公開の管理（Managed publishing）がオンだと確認できていません。オフのまま送ると、審査の承認後に自動で公開されます。"
                    "Play ConsoleのPublishing overviewで確かめ、record-store-state <ID> managed_publishing --value on で記録してください（24時間有効）。")
            return {"play_release": {"track": play_track_name(release), "status": "completed",
                                     "replaces": remote.get("other_builds", [])},
                    "after_review": "承認後に本人がPlay Consoleで公開します（公開の管理がオンの間）。" if release["publication"] == "manual"
                                    else "承認後に自動で公開されます（公開の管理がオンなら、本人の公開を待ちます）。",
                    "also_sent": "Play Consoleで保存済み・未送信の変更も、一緒に審査へ送られることがあります。"}
        if action == "submit" and release.get("first"):
            detail = "初回審査の承認後は自動公開される可能性があります。公開条件も併せて確認してください。"
        else:
            detail = "Publishing overviewで対象版と、同時に送信される変更の範囲を確認してください。"
        raise StoreError("Play Consoleでの操作が必要です。" + detail)

    def apply(self, action, remote, operation):
        """Build a new edit from the approved content, read it back, then commit it. Until the commit nothing has been sent,
        so a failure before it is never an unknown outcome."""
        try:
            edit = self.new_edit()
            if not isinstance(edit, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", edit):
                raise StoreError("Playが返した編集IDを確認できません。")
            self.stage_edit(edit, **self.content, send=True)
        except StoreError as exc:
            raise StoreError(f"{exc} 審査には送っていません。", status=exc.status) from None
        if self.committing:
            self.committing(edit)
        try:
            self.client.request(f"{self.edits}/{edit}:commit", "POST", params={"changesInReviewBehavior": "ERROR_IF_IN_REVIEW"})
        except StoreError as exc:
            if exc.uncertain or exc.status != 400:
                raise
            raise StoreError("Google Playが送信を受け付けませんでした。審査中の変更があるか、差し戻しのあとでPlay Consoleからの送信が必要な状態です。"
                             "Publishing overviewで確認してください。", status=400) from None

    def reconciled(self, action, before, remote, release, operation):
        return (action == "submit" and before.get("app") == remote.get("app") and remote.get("versionCode") == release["build"]
                and remote.get("state") in PLAY_SENT and before.get("state") not in PLAY_SENT)

    def submission_outcome(self, operation, _version_id=None):
        """`draft` while the edit of an earlier request is still open, so it was not committed. An edit Play no longer has
        was committed, or dropped: that cannot be told apart here, so the answer is None."""
        edit = operation.get("edit")
        if not edit:
            return "draft"
        try:
            self.client.request(f"{self.edits}/{edit}")
        except StoreError as exc:
            if exc.status in (400, 404):
                return None
            raise
        return "draft"
