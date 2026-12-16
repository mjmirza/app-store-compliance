"""保存先（案件の台帳などを置くフォルダ）の場所の決め方。

新しい保存先は `~/Library/Application Support/LaunchTower`。改名前（StoreGate）の保存先
`~/Library/Application Support/StoreGate` は、新しい保存先へ移行するまでそのまま読む。

選び方は次の順で、先に当てはまったものを使う。
1. 環境変数 LAUNCHTOWER_WORKSPACE_DIR（旧名 STOREGATE_WORKSPACE_DIR）が指す場所。
2. 新しい保存先に記録がある（台帳、案件一覧、導入案内の状態、移行の印のどれか）。
3. 旧保存先に記録がある。
4. どちらにも無ければ新しい保存先（初めての利用）。

2 と 3 を「フォルダがあるか」でなく「記録があるか」で決めるのは、空のフォルダが先にできても、旧保存先の記録が
消えたように見えないようにするため。同じ規則は desktop/Sources/WorkspaceLocation.swift と scripts/guard-context.py にもある。"""
from pathlib import Path

NAME = "LaunchTower"
LEGACY_NAME = "StoreGate"
SAMPLE_NAME = "LaunchTower Prototype"
LEGACY_SAMPLE_NAME = "StoreGate Prototype"

LEDGER = "delivery.sqlite3"
MIGRATION_MARKER = ".migrated-from-storegate.json"
# 保存先に「記録がある」と見なすファイル。
DATA_FILES = (LEDGER, "delivery-workspace.json", "onboarding-state.json", "list-order.json", MIGRATION_MARKER)
SAMPLE_FILES = ("release-progress.json",)


def support_dir(home=None):
    return Path(home or Path.home()) / "Library/Application Support"


def default_workspace(home=None):
    return support_dir(home) / NAME


def legacy_workspace(home=None):
    return support_dir(home) / LEGACY_NAME


def default_sample(home=None):
    return support_dir(home) / SAMPLE_NAME


def legacy_sample(home=None):
    return support_dir(home) / LEGACY_SAMPLE_NAME


def has_data(folder, files=DATA_FILES):
    folder = Path(folder)
    return folder.is_dir() and any((folder / name).exists() for name in files)


def resolve(override=None, home=None):
    """使う保存先。override（環境変数の値）が空でなければそれ。"""
    if override and str(override).strip():
        return Path(override)
    new, old = default_workspace(home), legacy_workspace(home)
    if has_data(new):
        return new
    if has_data(old):
        return old
    return new


def resolve_sample(home=None):
    new, old = default_sample(home), legacy_sample(home)
    if has_data(new, SAMPLE_FILES):
        return new
    if has_data(old, SAMPLE_FILES):
        return old
    return new
