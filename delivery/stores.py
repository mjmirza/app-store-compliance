"""Store API clients. Credentials remain in the invoking process."""
import base64
import binascii
import json
import os
import re
from pathlib import Path
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

import appleauth


class StoreError(ValueError):
    def __init__(self, message, uncertain=False, status=None):
        super().__init__(message)
        self.uncertain = uncertain
        self.status = status


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    def __init__(self, base, target):
        self.base = base
        name = target.get("auth_env")
        supplied = os.environ.get(name, "").strip() if name else ""
        self.minter = None
        apple = urlparse(base).netloc == "api.appstoreconnect.apple.com"
        if supplied and not supplied.startswith("op://"):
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
        self.opener = build_opener(NoRedirect())

    @property
    def token(self):
        if self.minter:
            try:
                return self.minter.token()
            except appleauth.AuthError as exc:
                raise StoreError(str(exc)) from None
        return self._token

    def request(self, path, method="GET", data=None, params=None, *, media=None):
        url = path if path.startswith("https://") else self.base + path
        parsed = urlparse(url)
        if (parsed.scheme != "https" or parsed.netloc != urlparse(self.base).netloc
                or parsed.username or parsed.password or parsed.fragment):
            raise StoreError("ストアAPIの応答に予定外の接続先が含まれています。")
        if params:
            url += "?" + urlencode(params)
        body = json.dumps(data).encode() if data is not None else None
        content_type = "application/json"
        if media:
            source, content_type = media
            body = source.read_bytes()
        request = Request(url, body, {"Authorization": "Bearer " + self.token, "Content-Type": content_type},
                          method=method)
        try:
            with self.opener.open(request, timeout=120 if media else 30) as response:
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
    "contactFirstName": "STOREGATE_REVIEW_CONTACT_FIRST_NAME",
    "contactLastName": "STOREGATE_REVIEW_CONTACT_LAST_NAME",
    "contactPhone": "STOREGATE_REVIEW_CONTACT_PHONE",
    "contactEmail": "STOREGATE_REVIEW_CONTACT_EMAIL",
}


def review_contact_from_env():
    contact = {field: os.environ.get(variable, "").strip() for field, variable in REVIEW_CONTACT_ENV.items()}
    if any(not value or not value.isprintable() or value.startswith("op://") for value in contact.values()):
        raise StoreError("審査連絡先4項目を認証ランナー経由で環境変数に渡してください。")
    if not re.fullmatch(r"\+[1-9][0-9]{1,14}", contact["contactPhone"]):
        raise StoreError("審査連絡先の電話番号はプラス記号と国番号を含む形式で入力してください。")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+", contact["contactEmail"]):
        raise StoreError("審査連絡先のメールアドレスの形式を確認してください。")
    return contact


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
        if remote["state"] != "PREPARE_FOR_SUBMISSION":
            raise StoreError("App Store Connectで対象版の編集可能な下書きを確認してください。")
        localizations = self.localizations(remote["version_id"])
        changes = {}
        for locale in self.target["locales"]:
            if locale not in localizations:
                raise StoreError(f"App Store Connectで掲載言語 {locale} を登録してください。")
            folder = Path(release["metadata"]) / locale
            fields = {"description": "description", "keywords": "keywords", "support_url": "supportUrl",
                      "marketing_url": "marketingUrl", "promotional_text": "promotionalText", "release_notes": "whatsNew"}
            changes[locale] = {field: (folder / (file + ".txt")).read_text().strip()
                               for file, field in fields.items() if (folder / (file + ".txt")).is_file()}
            if not {"description", "keywords", "supportUrl"} <= changes[locale].keys():
                raise StoreError(f"{locale} の説明文・キーワード・サポートURLの原稿を確認してください。")
        sync(self.client, self.app, {locale: row["id"] for locale, row in localizations.items()}, self.target, images)
        for locale, fields in changes.items():
            row = localizations[locale]
            patch = {key: value for key, value in fields.items() if row["attributes"].get(key) != value}
            if patch:
                self.client.request(f"/v1/appStoreVersionLocalizations/{row['id']}", "PATCH",
                                    object_data("appStoreVersionLocalizations", id=row["id"], attributes=patch))
        actual = self.localizations(remote["version_id"])
        if any(actual[locale]["attributes"].get(key) != value
               for locale, fields in changes.items() for key, value in fields.items()):
            raise StoreError("App Store Connectから読み戻した掲載原稿が一致しません。")
        return {"state": "draft_verified", "localizations": sorted(changes), "screenshots": len(images)}

    def sync_review_details(self, release, attributes, state, label):
        """Write App Review fields on the version draft and read them back. Only changed fields are sent."""
        remote = self.status(release)
        if (remote.get("state") != "PREPARE_FOR_SUBMISSION" or remote.get("build") != release["build"]
                or remote.get("build_state") != "VALID"):
            raise StoreError("App Store Connectで対象版と有効なビルドの下書きを確認してください。")
        version_id = remote["version_id"]
        path = f"/v1/appStoreVersions/{version_id}/appStoreReviewDetail"
        kind = "appStoreReviewDetails"
        fields = {f"fields[{kind}]": ",".join(attributes)}
        previous = self.client.request(path, params=fields)["data"]
        if previous is None:
            self.client.request(f"/v1/{kind}", "POST", object_data(
                kind, attributes=attributes, relationships={"appStoreVersion": ref("appStoreVersions", version_id)}))
        else:
            patch = {key: value for key, value in attributes.items() if previous["attributes"].get(key) != value}
            if not patch:
                return {"state": state}
            self.client.request(f"/v1/{kind}/{previous['id']}", "PATCH",
                                object_data(kind, id=previous["id"], attributes=patch))
        actual = self.client.request(path, params=fields)["data"]
        if not actual or any(actual["attributes"].get(key) != value for key, value in attributes.items()):
            raise StoreError(f"App Store Connectから読み戻した{label}が一致しません。")
        return {"state": state}

    def sync_review_contact(self, release, contact):
        return self.sync_review_details(release, contact, "review_contact_verified", "審査連絡先")

    def sync_review_notes(self, release, notes):
        return self.sync_review_details(release, {"notes": notes}, "review_notes_verified", "審査メモ")

    def editable_app_info(self):
        infos = list(self.client.elements(f"/v1/apps/{self.app}/appInfos"))
        editable = [row for row in infos if (row["attributes"].get("state") or row["attributes"].get("appStoreState"))
                    == "PREPARE_FOR_SUBMISSION"]
        return get_one(editable, "App Store Connectで編集可能なアプリ情報を一意に特定できません。")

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
        if remote.get("state") != "PREPARE_FOR_SUBMISSION":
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

    def free_price_state(self):
        """(base territory, whether every manual price is free) for the app's price schedule; (None, None) if unset."""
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
                amounts.append(included[("appPricePoints", point["id"])]["customerPrice"])
        return base, (all(float(amount) == 0 for amount in amounts) if amounts else None)

    def sync_free_price(self, release, base_territory=None):
        """Make the app free. A priced app is never overwritten; that decision stays with the owner."""
        if str(release.get("price") or "").strip().lower() != "free":
            raise StoreError("無料以外の価格はApp Store Connectの公式画面で設定してください。")
        remote = self.status(release)
        if remote.get("state") != "PREPARE_FOR_SUBMISSION":
            raise StoreError("App Store Connectで対象版の編集可能な下書きを確認してください。")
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
        point = get_one(points, f"{territory} の無料の価格ポイントを一意に特定できません。")
        temporary = "${price-0}"
        self.client.request("/v1/appPriceSchedules", "POST", {
            "data": {"type": "appPriceSchedules", "attributes": {},
                     "relationships": {"app": ref("apps", self.app), "baseTerritory": ref("territories", territory),
                                       "manualPrices": {"data": [{"type": "appPrices", "id": temporary}]}}},
            "included": [{"type": "appPrices", "id": temporary, "attributes": {"startDate": None},
                          "relationships": {"appPricePoint": ref("appPricePoints", point["id"])}}]})
        base, free = self.free_price_state()
        if free is not True or base != territory:
            raise StoreError("App Store Connectから読み戻した価格が無料になっていません。")
        return {"state": "price_verified", "base_territory": territory}

    def sync_age_rating(self, release, answers):
        """Set the age-rating questionnaire answers on the editable app info and read them back."""
        remote = self.status(release)
        if remote.get("state") != "PREPARE_FOR_SUBMISSION":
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
            if remote["state"] not in {"PREPARE_FOR_SUBMISSION", "READY_FOR_REVIEW", "DEVELOPER_REJECTED", "REJECTED", "METADATA_REJECTED"}:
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


def play_track_name(track):
    return "qa" if track == "internal" else track


class Google:
    def __init__(self, target):
        if target.get("store_id") != target["bundle"] or not target.get("provider"):
            raise StoreError("Play Consoleのアカウントとアプリの登録を照合してください。")
        self.client = Client("https://androidpublisher.googleapis.com", target)
        self.app = target["bundle"]

    def status(self, release):
        track = play_track_name(release["track"])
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

    def new_edit(self):
        return self.client.request(self.edits, "POST", {})["id"]

    def stage_edit(self, edit, release, images, locales, artifact_sha):
        from builds import digest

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
            self.client.request(url, "PUT", {**listing, "language": locale})
            result = self.client.request(url)
            if any(result.get(key) != value for key, value in listing.items()):
                raise StoreError("Playから読み戻した原稿が一致しません。")
            for slot, image_type in {"phone": "phoneScreenshots", "feature": "featureGraphic", "icon": "icon"}.items():
                expected = [row for row in images if row["locale"] == locale and row["slot"] == slot]
                if not expected:
                    continue
                endpoint = f"{base}/listings/{locale}/{image_type}"
                previous = [row.get("sha256", "").lower() for row in self.client.request(endpoint).get("images", [])]
                hashes = [row["sha256"] for row in expected]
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
        track = play_track_name(release["track"])
        endpoint = f"{base}/tracks/{track}"
        value = self.client.request(endpoint)
        drafts = value.get("releases", [])
        expected = {"versionCodes": [release["build"]], "name": release["version"], "status": "draft"}
        if not drafts:
            self.client.request(endpoint, "PUT", {"track": track, "releases": [expected]})
        result = self.client.request(endpoint)
        rows = result.get("releases", [])
        if (result.get("track") != track or len(rows) != 1
                or any(rows[0].get(key) != field for key, field in expected.items())):
            raise StoreError("Playのトラックに別の配信があります。Play Consoleで差分を確認してください。")
        self.client.request(base + ":validate", "POST")
        return {"state": "uncommitted_edit_verified", "edit": edit, "track": release["track"], "versionCode": release["build"]}

    def describe(self, action, release, remote):
        if action == "submit" and release.get("first"):
            detail = "初回審査の承認後は自動公開される可能性があります。公開条件も併せて確認してください。"
        else:
            detail = "Publishing overviewで対象版と、同時に送信される変更の範囲を確認してください。"
        raise StoreError("Play Consoleでの操作が必要です。" + detail)
