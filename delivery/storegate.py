#!/usr/bin/env python3
"""旧名の入口。Launch Tower の配信エンジンの本体は delivery/launchtower.py にある。

これまでの `python3 delivery/storegate.py <コマンド>` は、そのまま同じ動きをする。引数、標準入力、終了コードは
launchtower.py のものをそのまま返す。新しい手順や文書では delivery/launchtower.py を使う。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import launchtower

if __name__ == "__main__":
    sys.exit(launchtower.main())
