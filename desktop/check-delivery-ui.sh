#!/usr/bin/env bash
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(dirname "$here")"
state_root="$(cd "${TMPDIR:-/private/tmp}" && pwd -P)"
qa_dir="$(mktemp -d "${LAUNCHTOWER_UI_BUILD_ROOT:-$state_root}/storegate-delivery-ui.XXXXXX")"
workspace="$(mktemp -d "$state_root/storegate-delivery-state.XXXXXX")"
build="$qa_dir/build"
bundle="$build/Launch Tower.app"
export TMPDIR="$qa_dir/tmp"
mkdir -p "$TMPDIR"
printf 'Launch Tower UI fixture: %s\nState: %s\n' "$qa_dir" "$workspace"

LAUNCHTOWER_SWIFT_JOBS=1 LAUNCHTOWER_DESKTOP_BUILD_DIR="$build" bash "$here/build.sh"
xcrun --sdk macosx swiftc -swift-version 6 -D LAUNCHTOWER_UI_CHECK -target "$(uname -m)-apple-macosx14.0" \
  -j 1 -module-cache-path "$build/ModuleCache" \
  "$here/Sources/SharedDeliveryView.swift" "$here/Sources/TestingPane.swift" "$here/Sources/ResumePane.swift" "$here/Sources/ReleaseIntakePane.swift" "$here/Sources/StartGuidePane.swift" "$here/Sources/StoreIdsPane.swift" "$here/Sources/LaunchTowerView.swift" "$here/Sources/JourneyRail.swift" "$here/Sources/ReleaseListModel.swift" "$here/Sources/ReleaseRow.swift" "$here/Sources/GlassSurface.swift" \
  "$here/Sources/LaunchTowerBridge.swift" "$here/Sources/ThumbnailCache.swift" "$here/Sources/DeliveryCommandText.swift" \
  "$here/Sources/ReleaseFlow.swift" "$here/Sources/DeliveryInputs.swift" "$here/Sources/DeliveryFlow.swift" \
  "$here/Sources/ArchiveInspection.swift" "$here/Sources/DeliveryAudit.swift" "$here/Sources/DeliveryStore.swift" \
  "$here/Tests/SharedDeliveryUIChecks.swift" -o "$bundle/Contents/MacOS/LaunchTower"
tools="$bundle/Contents/Resources/LaunchTowerTools/delivery"
mv "$tools/launchtower.py" "$tools/launchtower_engine.py"
cp "$here/Tests/journey_fixture_engine.py" "$tools/launchtower.py"
/usr/libexec/PlistBuddy -c 'Set :CFBundleIdentifier io.github.taigashinohara.storegate.delivery-ui-check' "$bundle/Contents/Info.plist"
/usr/bin/codesign --force --sign - "$bundle"

mkdir -p "$qa_dir/bin"
cat > "$qa_dir/bin/xcrun" <<'SH'
#!/usr/bin/env bash
if [[ "$1" == devicectl && "$2" == list && "$3" == devices ]]; then
    printf '%s\n' '{"result":{"devices":[]}}'
else
    exec /usr/bin/xcrun "$@"
fi
SH
chmod +x "$qa_dir/bin/xcrun"
export PATH="$qa_dir/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1
python3 - "$repo" "$workspace" <<'PY'
import json
from pathlib import Path
import sys

repo, fixture = map(Path, sys.argv[1:])
profile = {"id": "fixture", "name": "Launch Tower UI Fixture", "repo": str(repo), "targets": {
    "android": {"bundle": "org.example.fixture", "build_method": "ci"},
    "ios": {"bundle": "org.example.fixture", "build_method": "ci", "store_id": "123", "provider": "fixture"}
}}
(fixture / "profile.json").write_text(json.dumps(profile))
release = {"app": "fixture", "version": "1.0.12", "build": "108"}
(fixture / "android.json").write_text(json.dumps({**release, "platform": "android", "track": "internal",
    "test_plan": {"Android QA": ["PDFを開く"]}}))
(fixture / "ios.json").write_text(json.dumps({**release, "platform": "ios", "track": "production", "price": "JPY 300"}))
PY
engine="$bundle/Contents/Resources/LaunchTowerTools/delivery/launchtower.py"
gate() { python3 "$engine" --workspace "$workspace" "$@" >/dev/null; }
cp "$here/Tests/Fixtures/"journey-*.json "$workspace/"
gate register "$workspace/profile.json"
gate release "$workspace/android.json"
gate release "$workspace/ios.json"
gate record-store-conditions fixture/ios/1.0.12/108/production \
    --source https://appstoreconnect.apple.com/apps/123/distribution/ios/version/inflight \
    --values-json '{"agreements":"active","regions":["JP"]}'
id=fixture/android/1.0.12/108/internal
gate test-link "$id" --url https://play.google.com/apps/testing/org.example.fixture
gate record-test "$id" distribution --outcome pass --source store --note '対象トラックが有効'
gate record-test "$id" participation --outcome pass --source tester --device 'Android QA' --note '参加した'
gate record-test "$id" availability --outcome blocked --source tester --device 'Android QA' --note 'アイテムが見つからない'
gate record-test "$id" installation --outcome pass --source tester --device 'Android QA' --version 1.0.12 \
    --build 108 --build-source store --note 'Playから取得'

LAUNCHTOWER_UI_STATE_ROOT="$state_root" bash "$here/run-ui-check.sh" "$bundle" "$workspace" python3 -c '
from pathlib import Path
import sys, time

result = Path(sys.argv[1]) / "ui-result.txt"
pid = int(sys.argv[2])
for _ in range(600):
    if result.exists():
        message = result.read_text()
        if message != "pass":
            sys.exit(message)
        print("GUI check passed. Unreadable list and retry, intake save and reopen, preflight, invitation, QA history, approval packet, and journey rail.")
        break
    time.sleep(0.3)
else:
    sys.exit(f"Launch Tower GUI test PID {pid} did not finish.")
' "$workspace"
