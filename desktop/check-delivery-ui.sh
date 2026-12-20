#!/usr/bin/env bash
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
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
  "$here/Sources/SharedDeliveryView.swift" "$here/Sources/TestingPane.swift" "$here/Sources/ResumePane.swift" "$here/Sources/ReleaseIntakePane.swift" "$here/Sources/StartGuidePane.swift" "$here/Sources/StartGuideChoices.swift" "$here/Sources/StartGuideChoiceViews.swift" "$here/Sources/MissingQuestionsPane.swift" "$here/Sources/DeveloperToolsHelp.swift" "$here/Sources/StoreIdsPane.swift" "$here/Sources/LaunchTowerView.swift" "$here/Sources/JourneyRail.swift" "$here/Sources/SimpleStatus.swift" "$here/Sources/SimpleStatusView.swift" "$here/Sources/ReleaseListModel.swift" "$here/Sources/ReleaseRow.swift" "$here/Sources/GlassSurface.swift" \
  "$here/Sources/LaunchTowerBridge.swift" "$here/Sources/ThumbnailCache.swift" "$here/Sources/DeliveryCommandText.swift" "$here/Sources/ReleaseNotice.swift" \
  "$here/Sources/ReleaseFlow.swift" "$here/Sources/DeliveryInputs.swift" "$here/Sources/DeliveryFlow.swift" \
  "$here/Sources/ArchiveInspection.swift" "$here/Sources/DeliveryAudit.swift" "$here/Sources/DeliveryStore.swift" \
  "$here/Tests/SharedDeliveryUIChecks.swift" -o "$bundle/Contents/MacOS/LaunchTower"
tools="$bundle/Contents/Resources/LaunchTowerTools/delivery"
mv "$tools/launchtower.py" "$tools/launchtower_engine.py"
cp "$here/Tests/journey_fixture_engine.py" "$tools/launchtower.py"
/usr/libexec/PlistBuddy -c 'Set :CFBundleIdentifier io.github.taigashinohara.launchtower.delivery-ui-check' "$bundle/Contents/Info.plist"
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
# 検査対象のアプリのソースは、この検査専用の小さなGit管理下のフォルダにする。エンジンはソースがGit管理下
# （HEAD のコミットがある）ことを前提に確認票などを作る。この検査を流す場所（`git archive` の写しなど）の
# 状態に左右されないよう、流す場所のリポジトリを使わない。利用者の設定は読まない。
app_repo="$qa_dir/app"
mkdir -p "$app_repo"
printf 'StoreGate UI fixture app\n' > "$app_repo/README.md"
isolated_git() {
    GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null git -C "$app_repo" \
        -c user.name=fixture -c user.email=fixture@example.com -c commit.gpgsign=false -c core.hooksPath=/dev/null "$@"
}
isolated_git init -q
isolated_git add README.md
isolated_git commit -q -m fixture
python3 - "$app_repo" "$workspace" <<'PY'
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

# 画面から登録して自動の作業が始まることを確かめるため、登録の手前まで質問に答えた下書きを用意する。
python3 - "$engine" "$workspace" "$app_repo" <<'PY'
import json
import subprocess
import sys

engine, workspace, repo = sys.argv[1:]
values = {"platforms": "ios", "app_source": "existing", "name": "Second App", "bundle": "org.example.second",
          "framework": "ci", "default_language": "ja", "locales": "ja", "sku": "second", "price_type": "free",
          "purchases": "no", "version": "1.0", "build": "1", "bundle_confirm": "yes",
          "apple_account": "have", "mac": "yes"}


def start(*arguments):
    output = subprocess.run([sys.executable, engine, "--workspace", workspace, "start", "--screen", *arguments],
                            capture_output=True, text=True).stdout
    answer = json.loads(output)
    if "start" not in answer:
        sys.exit(f"登録の下書きを用意できません: {answer.get('error')}")
    return answer["start"]


report = start("--quick", "--answers-json", json.dumps({"repo": repo}))
for _ in range(20):
    if report["state"] != "in_progress":
        break
    keys = [question["key"] for question in report["round"]["questions"]]
    missing = [key for key in keys if key not in values]
    if missing:
        sys.exit(f"登録の質問に答えがありません: {missing}")
    report = start("--answers-json", json.dumps({key: values[key] for key in keys}))
if report["state"] != "ready":
    sys.exit(f"登録の手前まで進みません: {report['state']}")
PY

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
