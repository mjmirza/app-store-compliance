#!/usr/bin/env bash
# Launch Tower を、ダブルクリックで開けるディスクイメージ（.dmg）にまとめる。
#
#   bash desktop/package.sh [出力フォルダ]
#
# 署名と公証は、本人の Mac にある資格情報だけを使う。このスクリプトは鍵もパスワードも受け取らず、表示もしない。
#   LAUNCHTOWER_SIGN_IDENTITY   Developer ID Application の証明書の名前（キーチェーンにあるもの）。未設定なら仮の署名。
#   LAUNCHTOWER_NOTARY_PROFILE  `xcrun notarytool store-credentials` で本人が保存したプロファイル名。未設定なら公証しない。
# 仮の署名のまま配ると、受け取った人の Mac は初回に「開けません」と止める。その開き方は desktop/INSTALL.md に書いた。
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(dirname "$here")"
out="${1:-$here/.dist}"
version="$(tr -d '[:space:]' < "$repo/VERSION")"
identity="${LAUNCHTOWER_SIGN_IDENTITY:-}"
profile="${LAUNCHTOWER_NOTARY_PROFILE:-}"

if [[ -n "$profile" && -z "$identity" ]]; then
  printf '公証には Developer ID の署名が要ります。LAUNCHTOWER_SIGN_IDENTITY も設定してください。\n' >&2
  exit 2
fi

work="$(mktemp -d "${TMPDIR:-/tmp}/launchtower-package.XXXXXX")"
trap 'rm -rf "$work"' EXIT

# 製品用の最適化でビルドする。既存のビルド先（普段使いの .app）には触れない。
LAUNCHTOWER_DESKTOP_BUILD_DIR="$work/build" bash "$here/build.sh" --release >/dev/null
app="$work/build/Launch Tower.app"
[[ -d "$app" ]] || { printf 'ビルドした .app が見つかりません。\n' >&2; exit 1; }

# 中身の版を VERSION にそろえる（Finder の「情報を見る」に出る番号）。
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $version" "$app/Contents/Info.plist" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string $version" "$app/Contents/Info.plist"

if [[ -n "$identity" ]]; then
  /usr/bin/codesign --force --deep --options runtime --timestamp --sign "$identity" "$app"
  signed="Developer ID"
else
  /usr/bin/codesign --force --deep --sign - "$app"
  signed="仮の署名（ad-hoc）"
fi
/usr/bin/codesign --verify --deep --strict "$app"

# アプリと「アプリケーション」フォルダへの近道を並べ、ドラッグで入れられるようにする。
stage="$work/stage"
mkdir -p "$stage"
/usr/bin/ditto "$app" "$stage/Launch Tower.app"
ln -s /Applications "$stage/アプリケーション"
cp "$here/INSTALL.md" "$stage/はじめにお読みください.md"

mkdir -p "$out"
dmg="$out/Launch-Tower-$version.dmg"
rm -f "$dmg"
/usr/bin/hdiutil create -quiet -volname "Launch Tower $version" -srcfolder "$stage" -fs HFS+ -format UDZO "$dmg"

if [[ -n "$identity" ]]; then
  /usr/bin/codesign --force --timestamp --sign "$identity" "$dmg"
fi
if [[ -n "$profile" ]]; then
  xcrun notarytool submit "$dmg" --keychain-profile "$profile" --wait
  xcrun stapler staple "$dmg"
  notarized="済み"
else
  notarized="していません"
fi

printf '%s\n' "$dmg"
printf '署名: %s / 公証: %s\n' "$signed" "$notarized" >&2
