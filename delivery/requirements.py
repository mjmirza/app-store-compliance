"""Record only conditions actually observed for an account, app or release."""
import re
from urllib.parse import urlsplit


CONDITIONS = {
    "account": ("アカウント・認証", {"ready", "sign_in", "identity", "restricted", "unknown"}),
    "agreements": ("契約・規約", {"active", "action_required", "unknown"}),
    "production_access": ("製品版アクセス", {"granted", "not_required", "application_available", "closed_test_required", "unknown"}),
    "minimum_testers": ("必要な参加者数", None),
    "minimum_days": ("必要な連続参加日数", None),
    "opted_in_testers": ("参加中の人数", None),
    "regions": ("ストアの設定地域", None),
    "declarations": ("ストアの申告", None),
}
APP_CONDITIONS = {"account", "agreements", "production_access", "minimum_testers", "minimum_days", "opted_in_testers"}
ANDROID_ONLY = {"production_access", "minimum_testers", "minimum_days", "opted_in_testers"}
DECLARATIONS = {"data_safety", "target_audience", "child_law_attestation", "age_rating", "app_privacy",
                "encryption", "advertising", "app_access", "content_rights", "trader_status", "foreground_service"}


def console_source(value, target, *, app_required=False):
    platform = target["platform"]
    store_id = target.get("store_id")
    host = "play.google.com" if platform == "android" else "appstoreconnect.apple.com"
    url = urlsplit(value)
    if (url.scheme, url.netloc) != ("https", host) or url.query or url.fragment or {".", ".."} & set(url.path.split("/")) or not re.fullmatch(
        r"/[A-Za-z0-9_./-]+", url.path
    ) or (platform == "android" and not url.path.startswith("/console/")):
        raise ValueError("対象ストアの管理画面URLを指定してください。")
    if platform == "android":
        developer, app = target.get("play_console_developer_id"), target.get("play_console_app_id")
        match = re.match(r"^/console/(?:u/[0-9]+/)?developers/([0-9]+)(?:/app/([0-9]+)(?:/|$)|/(?!app(?:/|$))|$)", url.path)
        if app_required and not (match and match[2]):
            raise ValueError("Play Consoleで対象アプリを開いた画面のURLを指定してください。")
        if not (developer and app):
            raise ValueError("対象のPlay Consoleの開発者IDとアプリIDをプロファイルに登録してください。")
        if not match or match[1] != developer or (match[2] is not None and match[2] != app):
            raise ValueError("対象アプリとアカウントに一致するPlay ConsoleのURLを指定してください。")
    else:
        app = re.match(r"^/apps/([0-9]+)(?:/|$)", url.path)
        if (app_required and not app) or (app and app[1] != store_id):
            raise ValueError("対象のApp Store ConnectアプリIDと一致する管理画面URLを指定してください。")
    return value


def validate(values, platform):
    if not isinstance(values, dict) or not values or values.keys() - CONDITIONS.keys():
        raise ValueError("確認したストア条件を指定してください。")
    for key, value in values.items():
        choices = CONDITIONS[key][1]
        if platform != "android" and key in ANDROID_ONLY:
            raise ValueError("製品版アクセスとクローズドテストはGoogle Playの条件です。")
        if value == "unknown":
            continue
        if choices is not None:
            valid = isinstance(value, str) and value in choices
        elif key == "regions":
            valid = isinstance(value, list) and all(isinstance(code, str) and re.fullmatch(r"[A-Z]{2}", code) for code in value)
            if valid:
                values[key] = sorted(set(value))
        elif key == "declarations":
            valid = (isinstance(value, dict) and bool(value) and not value.keys() - DECLARATIONS
                     and all(isinstance(status, str) and status in {"pending", "draft", "complete", "unknown", "not_applicable"}
                             for status in value.values()))
        else:
            valid = type(value) is int and 0 <= value <= 100000 and (value > 0 or key == "opted_in_testers")
        if not valid:
            raise ValueError(f"{CONDITIONS[key][0]}の形式を確認してください。")
    return values


def production_access_blocked(conditions):
    return (conditions.get("production_access", {}).get("value") in {"closed_test_required", "application_available"})
