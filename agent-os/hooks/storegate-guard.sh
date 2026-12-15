#!/usr/bin/env bash
# 旧名の入口。StoreGate の名前のまま、チェックアウトの agent-os/hooks/storegate-guard.sh を呼んでいる手順や設定を
# 壊さないために残している。引数・標準入力・終了コードはそのまま launchtower-guard.sh に渡す。
# 導入先（~/.claude/hooks など）には入れない。新しい手順では launchtower-guard.sh を使う。
exec bash "$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)/launchtower-guard.sh" "$@"
