"""Launch Tower の環境変数の名前。

変数名は LAUNCHTOWER_ で始める。旧名の STOREGATE_ も、新しい名前が未設定か空のあいだは同じ意味で読むので、
認証ランナー（op run など）の設定ファイルを書き換えていない利用者の実行は止まらない。両方が設定されているときは新しい名前が勝つ。
値はここで読むだけで、保存も表示もしない。"""
import os

PREFIX = "LAUNCHTOWER_"
OLD_PREFIX = "STOREGATE_"


def old_name(name):
    """LAUNCHTOWER_X に対する旧名 STOREGATE_X。接頭辞が LAUNCHTOWER_ でない名前には旧名がなく、None を返す。"""
    return OLD_PREFIX + name[len(PREFIX):] if name.startswith(PREFIX) else None


def both(name):
    """新旧の名前。環境から取り除くときなど、両方を同じに扱うために使う。"""
    old = old_name(name)
    return (name, old) if old else (name,)


def get(name, default="", environ=None):
    """新しい名前の値。未設定か空なら旧名の値。どちらも無ければ default。"""
    source = os.environ if environ is None else environ
    for candidate in both(name):
        value = source.get(candidate)
        if value and value.strip():
            return value
    return default
