"""登録済みアプリの掲載言語（各対象の locales）を、後から足す・外す。プロファイルの値を書き換えるだけで、ストアには触れない。

言語コードは data/store-locales.json に従い、各ストアの書き方に直して保存する。先頭は既定の言語なので外せない。
"""
import store_locales


def apply(targets, platform, add, remove):
    """targets を書き換え、変えた内容（"android: +en-US" の形）を返す。どれか1つでも受け取れなければ、何も変えずに断る。"""
    if platform and platform not in targets:
        raise ValueError(f"このアプリには {platform} の対象がありません。")
    if not add and not remove:
        return []
    data = store_locales.table()
    if not data:
        raise ValueError("言語の一覧（data/store-locales.json）を読み込めません。Launch Towerのファイルが揃っているか確認してください。")
    chosen = {name: targets[name] for name in ([platform] if platform else sorted(targets))}
    plans, changes = {}, []
    for name, target in chosen.items():
        family = "android" if name == "android" else "apple"
        store = store_locales.STORES[store_locales.store_of(family)]

        def code(typed):
            kept = store_locales.canonical(typed.strip(), data) if isinstance(typed, str) and typed.strip() else None
            found = store_locales.code_for(kept, family, data) if kept else None
            if found is None:
                raise ValueError(f"「{typed}」は、{store} の言語一覧（data/store-locales.json）にない言語です。")
            return found

        current = list(target.get("locales") or [])
        for typed in remove:
            found = code(typed)
            if found not in current:
                raise ValueError(f"{name} の掲載言語に「{found}」はありません（現在: {', '.join(current)}）。")
            if found == current[0]:
                raise ValueError(f"「{found}」は {name} の既定の言語（先頭）なので外せません。")
            current.remove(found)
            changes.append(f"{name}: -{found}")
        for typed in add:
            found = code(typed)
            if found not in current:
                current.append(found)
                changes.append(f"{name}: +{found}")
        plans[name] = current
    for name, current in plans.items():
        targets[name]["locales"] = current
    return changes
