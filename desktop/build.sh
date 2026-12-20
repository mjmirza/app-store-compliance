#!/usr/bin/env bash
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# 旧名 STOREGATE_DESKTOP_BUILD_DIR・STOREGATE_SWIFT_JOBS も、新しい名前が未設定のあいだは読む。
build="${LAUNCHTOWER_DESKTOP_BUILD_DIR:-${STOREGATE_DESKTOP_BUILD_DIR:-$here/.build}}"
bundle="$build/Launch Tower.app"
repo="$(dirname "$here")"
mkdir -p "$build/ModuleCache"
sdk="$(xcrun --sdk macosx --show-sdk-path)"
arch="$(uname -m)"

swift_build() {
  local jobs="${LAUNCHTOWER_SWIFT_JOBS:-${STOREGATE_SWIFT_JOBS:-$(sysctl -n hw.ncpu 2>/dev/null || echo 4)}}"
  xcrun --sdk macosx swiftc -j "$jobs" \
    -swift-version 6 -target "$arch-apple-macosx14.0" -sdk "$sdk" \
    -module-cache-path "$build/ModuleCache" "$@"
}

sync_file() {
  local src="$1" dst="$2"
  if [[ ! -f "$dst" || "$src" -nt "$dst" ]]; then
    cp "$src" "$dst"
  fi
}

sync_files_to_dir() {
  local dir="$1" src
  shift
  for src in "$@"; do
    sync_file "$src" "$dir/$(basename "$src")"
  done
}

build_icon() {
  local icns="$bundle/Contents/Resources/LaunchTower.icns"
  local source="$here/Resources/AppIcon.png"
  if [[ -f "$icns" && "$icns" -nt "$source" ]]; then
    return 0
  fi
  local iconset="$build/LaunchTower.iconset"
  local size retina
  mkdir -p "$iconset"
  for size in 16 32 128 256 512; do
    retina=$((size * 2))
    /usr/bin/sips -z "$size" "$size" "$source" \
      --out "$iconset/icon_${size}x${size}.png" >/dev/null
    /usr/bin/sips -z "$retina" "$retina" "$source" \
      --out "$iconset/icon_${size}x${size}@2x.png" >/dev/null
  done
  /usr/bin/iconutil --convert icns --output "$icns" "$iconset"
}

build_app() {
  local swift_flags=()
  if [[ "${1:-}" == "--release" ]]; then
    swift_flags=(-O -whole-module-optimization)
  fi
  swift_build ${swift_flags[@]+"${swift_flags[@]}"} "$here/Sources/"*.swift -o "$build/LaunchTower"
  mkdir -p "$bundle/Contents/MacOS" "$bundle/Contents/Resources"
  # 旧名（StoreGate）で作った実行ファイル・アイコン・同梱フォルダが既存の .app に残っていれば取り除く。
  rm -rf "$bundle/Contents/MacOS/StoreGate" "$bundle/Contents/Resources/StoreGate.icns" "$bundle/Contents/Resources/StoreGateTools" \
    "$bundle/Contents/Resources/skills/storegate-review"
  resources="$bundle/Contents/Resources/LaunchTowerTools"
  mkdir -p "$resources/scripts" "$resources/data" "$resources/delivery" "$resources/agent-os/hooks"
  build_icon
  sync_file "$here/Resources/audit_bridge.py" "$resources/audit_bridge.py"
  sync_files_to_dir "$resources/delivery" \
    "$repo/delivery/"{launchtower,storegate,envnames,workspace_location,workspace_migration,assets,builds,stores,apple_assets,apple_results,testing,jdk,preflight,workflow,readback,approval,intake,adb_inventory,requirements,leadtimes,idrules,start,fixplan,appleauth,flight,journey,update,pages,uploads,testers,contacts,listing_copy,regions,products,suggest,screenshot_sizes,app_preview,video_probe,store_lookup,creative_assets,policy_pages,device_capture,png_pixels,store_locales,android_capture,play_sizes,device_import,no_alpha,play_account,health_terms,dependencies,autopilot,build_settings,standing,storestate,source_version,locale_check,locale_edit,repo_hints,xcproj,existing_listing,apple_signing,buildlog,privacy_text,compose,compose_helper,compose_layout,compose_feature,chrome_trial,chrome_driver,chrome_draft,chrome_draft_compare,chrome_draft_evidence,chrome_qa,chrome_listing,chrome_rehearsal,osg_texts}.py
  sync_file "$repo/delivery/chrome_driver.cjs" "$resources/delivery/chrome_driver.cjs"
  sync_file "$repo/delivery/chrome_draft_browser.js" "$resources/delivery/chrome_draft_browser.js"
  sync_file "$repo/delivery/compose_render.swift" "$resources/delivery/compose_render.swift"
  local privacy_dst="$bundle/Contents/Resources/PrivacyInfo.xcprivacy"
  if [[ ! -f "$privacy_dst" || "$here/Resources/PrivacyInfo.xcprivacy" -nt "$privacy_dst" ]]; then
    # 検証してからコピーする。通らなければコピー先を消し、次の実行で検証が飛ばされないようにする。
    if ! python3 "$repo/scripts/validate-privacy-manifest.py" "$here/Resources/PrivacyInfo.xcprivacy"; then
      rm -f "$privacy_dst"
      return 1
    fi
    cp "$here/Resources/PrivacyInfo.xcprivacy" "$privacy_dst"
  fi
  mkdir -p "$bundle/Contents/Resources/skills/launchtower-review"
  sync_file "$here/Resources/skills/launchtower-review/SKILL.md" "$bundle/Contents/Resources/skills/launchtower-review/SKILL.md"
  mkdir -p "$resources/docs"
  sync_files_to_dir "$resources/docs" "$repo/docs/"{GO-NO-GO,PRE-SUBMISSION-CHECKLIST,EU-REGULATORY-2026,GLOBAL-REGULATORY-2026}.md
  sync_file "$repo/agent-os/hooks/launchtower-guard.sh" "$resources/agent-os/hooks/launchtower-guard.sh"
  sync_files_to_dir "$resources/scripts" \
    "$repo/scripts/metadata-audit.py" "$repo/scripts/ruling-register.py" \
    "$repo/scripts/macos-source-audit.py" "$repo/scripts/validate-privacy-manifest.py" \
    "$repo/scripts/android-target-sdk.py" "$repo/scripts/fleet-sweep.py" \
    "$repo/scripts/deadline-checker.py" "$repo/scripts/guard-context.py"
  local strings_dst="$bundle/Contents/Resources/ja.lproj/Audit.strings"
  if [[ ! -f "$strings_dst" || "$here/Resources/Audit.xcstrings" -nt "$strings_dst" ]]; then
    xcrun xcstringstool compile "$here/Resources/Audit.xcstrings" --output-directory "$bundle/Contents/Resources"
  fi
  sync_files_to_dir "$resources/data" \
    "$repo/data/rejection-patterns.json" "$repo/data/ruling-register.json" \
    "$repo/data/regulatory-deadlines.json" "$repo/data/store-lead-times.json" "$repo/data/store-id-rules.json" "$repo/data/update-checks.json" "$repo/data/pages-hosting.json" "$repo/data/store-contacts.json" "$repo/data/store-distribution-regions.json" "$repo/data/store-screenshot-sizes.json" "$repo/data/store-play-screenshot-rules.json" "$repo/data/store-app-preview-specs.json" "$repo/data/store-lookup-facts.json" "$repo/data/store-creative-assets.json" "$repo/data/policy-sentences.json" "$repo/data/store-locales.json" "$repo/data/play-account-restrictions.json" "$repo/data/health-declaration-terms.json" "$repo/data/dependency-declarations.json" "$repo/data/store-screenshot-composition.json" "$repo/data/listing-vocabulary.json" "$repo/data/guard-purpose-strings.json"
  sync_files_to_dir "$resources" "$repo/LICENSE" "$repo/NOTICE"
  local plist_dst="$bundle/Contents/Info.plist"
  if [[ ! -f "$plist_dst" || "$here/Info.plist" -nt "$plist_dst" ]]; then
    /usr/bin/plutil -lint "$here/Info.plist"
    cp "$here/Info.plist" "$plist_dst"
  fi
  mv -f "$build/LaunchTower" "$bundle/Contents/MacOS/LaunchTower"
  /usr/bin/codesign --force --sign - "$bundle"
  printf '%s\n' "$bundle"
}

case "${1:-}" in
  --test)
    swift_build "$here/Sources/OnboardingFlow.swift" "$here/Sources/OnboardingStore.swift" \
      "$here/Tests/OnboardingChecks.swift" -o "$build/OnboardingChecks"
    "$build/OnboardingChecks"
    swift_build "$here/Sources/ReleaseFlow.swift" "$here/Tests/ReleaseFlowChecks.swift" -o "$build/ReleaseFlowChecks"
    "$build/ReleaseFlowChecks"
    swift_build "$here/Sources/ReleaseFlow.swift" "$here/Sources/DeliveryInputs.swift" "$here/Sources/DeliveryFlow.swift" \
      "$here/Sources/ArchiveInspection.swift" "$here/Sources/DeliveryAudit.swift" \
      "$here/Sources/DeliveryStore.swift" \
      "$here/Tests/DeliveryFlowChecks.swift" -o "$build/DeliveryFlowChecks"
    "$build/DeliveryFlowChecks"
    swift_build "$here/Sources/ReleaseFlow.swift" "$here/Sources/DeliveryInputs.swift" "$here/Sources/DeliveryFlow.swift" \
      "$here/Sources/ArchiveInspection.swift" "$here/Sources/DeliveryAudit.swift" "$here/Sources/ReleaseListModel.swift" \
      "$here/Tests/ReleaseListChecks.swift" -o "$build/ReleaseListChecks"
    "$build/ReleaseListChecks"
    swift_build "$here/Sources/LaunchTowerBridge.swift" "$here/Sources/ThumbnailCache.swift" \
      "$here/Tests/BridgeAndThumbnailChecks.swift" -o "$build/BridgeAndThumbnailChecks"
    "$build/BridgeAndThumbnailChecks"
    swift_build "$here/Sources/DeliveryCommandText.swift" \
      "$here/Tests/DeliveryCommandTextChecks.swift" -o "$build/DeliveryCommandTextChecks"
    "$build/DeliveryCommandTextChecks"
    swift_build "$here/Sources/WorkspaceLocation.swift" \
      "$here/Tests/WorkspaceLocationChecks.swift" -o "$build/WorkspaceLocationChecks"
    "$build/WorkspaceLocationChecks"
    swift_build "$here/Sources/StartGuideChoices.swift" \
      "$here/Tests/StartGuideChoicesChecks.swift" -o "$build/StartGuideChoicesChecks"
    "$build/StartGuideChoicesChecks"
    swift_build "$here/Sources/SimpleStatus.swift" \
      "$here/Tests/SimpleStatusChecks.swift" -o "$build/SimpleStatusChecks"
    "$build/SimpleStatusChecks"
    ;;
  "")
    build_app
    ;;
  --release)
    build_app --release
    ;;
  *)
    printf 'Usage: bash %s [--test|--release]\n' "$0" >&2
    exit 2
    ;;
esac
