"""Where a caption may break into lines, and the lines it breaks into at a given width. Standard library only.

Nothing here measures text or finds words: the widths and the word boundaries come from the drawing helper
(compose_render.swift, through compose.py), so this module only decides, and the unit tests can run it on any machine.

How a caption is cut into pieces (a line breaks only between pieces):
  - spaces separate pieces; at a line break the space is dropped;
  - a run of letters, digits and other characters of a spaced script (Latin, Cyrillic, Greek, Hangul, Arabic, Hebrew and
    the rest) is one piece, so such a word is never broken and never hyphenated;
  - Japanese, Chinese, Thai, Lao, Khmer and Burmese write words without spaces. There the helper's word boundaries
    (Core Foundation's CFStringTokenizer, a macOS system framework, with the caption's language) are the places a line may
    break. Japanese words are first joined into phrases (文節) by `japanese_phrases`: particles and auxiliary verbs stay
    with the word before them, so 「小さなタイマー」 breaks as 小さな / タイマー and never as 小 / さな. The joining rules are
    Launch Tower's own approximation of 文節 (the system tokenizer gives no part of speech for Japanese), not a store rule;
  - without word boundaries (`words` None) a Chinese or Japanese character is a piece of its own and a run of Thai, Lao,
    Khmer or Burmese is one piece, as before the boundaries were used.
A piece wider than a whole line is broken into its characters (`parts`) only then: one at a time for Chinese and Japanese,
by character with its marks for Thai, Lao, Khmer and Burmese. A word of a spaced script is not broken: it stops the run.
Japanese line-breaking rules (行頭禁則・行末禁則) glue pieces together, between phrases and between the characters of a
broken phrase alike: a piece that starts with a character that may not begin a line (。、」ー っ and the like) stays on the
line before it, and a piece that ends with a character that may not end a line (「（ and the like) goes down with the piece
after it. Two dots of an ellipsis (……) or two dashes (——) stay together. The sets are Launch Tower's own reading of the usual
rules (JIS X 4051 lists the classes), not a store rule.

A line break written into the caption is always kept."""
import math
import unicodedata

SPACES = " \t"
# A line may not start with these (行頭禁則): closing brackets and quotes, sentence punctuation, the middle dot, the long
# vowel mark, small kana, iteration marks, and the closing signs that follow a number.
NO_START = frozenset(
    "、。，．,.:;!?！？：；・･‥…ー－‐゠–〜～)]}」』）］｝〕〉》】〙〗〟’”｠»"
    "ゝゞヽヾ々〻ぁぃぅぇぉっゃゅょゎゕゖァィゥェォッャュョヮヵヶㇰㇱㇲㇳㇴㇵㇶㇷㇸㇹㇺㇻㇼㇽㇾㇿ%％‰℃")
# A line may not end with these (行末禁則): opening brackets and quotes, and the signs written before a number.
NO_END = frozenset("([{「『（［｛〔〈《【〘〖〝‘“｟«¥￥$＄#＃")
# Two of these in a row are one mark and stay on one line (分離禁止).
TOGETHER = frozenset("…‥—―")
# The languages written right to left. Their captions are set with a right-to-left base direction, and a caption aligned
# to the start of the line is aligned to the right.
RTL_LANGUAGES = frozenset({"ar", "he", "iw", "fa", "ur", "yi", "ps", "ckb", "dv", "sd", "ug"})
# Thai, Lao, Myanmar (and its extensions), Khmer and Khmer symbols: scripts written without spaces between words.
UNSPACED_RANGES = ((0x0E00, 0x0EFF), (0x1000, 0x109F), (0x1780, 0x17FF), (0x19E0, 0x19FF), (0xA9E0, 0xA9FF),
                   (0xAA60, 0xAA7F))
# Signs that join the character after them into one (Khmer coeng, Myanmar virama), and Thai and Lao vowels written before
# the consonant they follow in speech: a broken word never ends a line on them.
JOIN_NEXT = frozenset("្္เแโใไເແໂໃໄ‍")
# Thai and Lao SARA AM are letters, not marks, but end the syllable before them: a broken word never starts a line on them.
JOIN_PREVIOUS = frozenset("ำຳๅ‌")

# Launch Tower's own approximation of Japanese phrases (文節), for the words CFStringTokenizer gives (it splits particles,
# auxiliary verbs and inflections off: 表示|さ|れ|ます). These words stay with the word before them.
JA_FUNCTION_WORDS = frozenset((
    # particles (助詞)
    "を", "に", "で", "が", "は", "も", "と", "の", "へ", "や", "か", "ね", "よ", "な", "わ", "ぞ", "さ", "し", "て", "ば",
    "から", "まで", "より", "ので", "のに", "けど", "けれど", "けれども", "など", "だけ", "しか", "ほど", "くらい", "ぐらい",
    "ばかり", "こそ", "でも", "とか", "なら", "って", "ながら", "つつ", "たり", "だり", "ずつ", "には", "では", "とは", "での",
    "との", "への", "へと", "からの", "までの", "ってば",
    # auxiliary verbs and inflection pieces (助動詞・活用語尾)
    "た", "だ", "ます", "まし", "ませ", "ましょ", "ましょう", "ん", "です", "でし", "でしょ", "でしょう", "だろ", "だろう", "ない",
    "なかっ", "なく", "なけれ", "なきゃ", "ず", "ぬ", "れ", "れる", "られ", "られる", "せ", "せる", "させ", "させる", "たい",
    "たく", "たかっ", "う", "よう", "たら", "だら", "ちゃ", "じゃ", "ちゃう", "じゃう",
    # suffixes that make one word of the verb before them (使い|やすい)
    "やすい", "やすく", "やすさ", "にくい", "にくく", "づらい", "づらく",
))
# する and できる after a noun written in kanji or katakana (共有|しよう, 変更|でき|ませ|ん): one phrase.
JA_SURU = frozenset(("す", "する", "しよう", "しよ", "しな", "すれ", "せよ", "でき", "できる", "できれ", "できず", "できな"))
# いる after the て form (読み込ん|で|い|ます): one phrase.
JA_AFTER_TE = frozenset(("い", "いる", "いた", "いて", "いな", "いれ"))
# Prefixes the tokenizer splits off (お|知ら|せ): they go with the word after them.
JA_PREFIXES = frozenset(("お", "ご", "御"))


def set_one_by_one(char):
    """Whether a line may break before and after this character on its own: kana, CJK ideographs, CJK punctuation and
    the full-width forms."""
    code = ord(char)
    return (0x3000 <= code <= 0x30FF or 0x31F0 <= code <= 0x31FF or 0x3400 <= code <= 0x4DBF
            or 0x4E00 <= code <= 0x9FFF or 0xF900 <= code <= 0xFAFF or 0xFE30 <= code <= 0xFE4F
            or 0xFF01 <= code <= 0xFF9F or 0x20000 <= code <= 0x3FFFF)


def unspaced(char):
    """Whether this character is of a script written without spaces between words (Thai, Lao, Khmer, Burmese)."""
    code = ord(char)
    return any(low <= code <= high for low, high in UNSPACED_RANGES)


def mark(char):
    return unicodedata.category(char).startswith("M") or 0xFE00 <= ord(char) <= 0xFE0F


def is_rtl(language):
    return str(language).replace("_", "-").split("-")[0].lower() in RTL_LANGUAGES


def is_japanese(language):
    return str(language or "").replace("_", "-").split("-")[0].lower() == "ja"


def kanji(char):
    code = ord(char)
    return 0x3400 <= code <= 0x4DBF or 0x4E00 <= code <= 0x9FFF or 0xF900 <= code <= 0xFAFF or 0x20000 <= code <= 0x3FFFF \
        or char in "々〆〇"


def katakana(char):
    code = ord(char)
    return 0x30A1 <= code <= 0x30FA or 0x31F0 <= code <= 0x31FF or 0xFF66 <= code <= 0xFF9D or char in "ーヽヾ"


def hiragana(char):
    return 0x3041 <= ord(char) <= 0x309F


def japanese_phrases(words):
    """The words of one paragraph joined into phrases (文節): a function word stays with the word before it, する and
    できる with a noun in kanji or katakana before them, いる with the て form, a prefix with the word after it, a number
    with the counter after it, and a run of katakana words or of kanji words (a compound) stays together. Spaces and
    punctuation are left where they are (the line-breaking rules handle punctuation). Launch Tower's own rules."""
    phrases, last, prefix = [], None, ""
    for word in words:
        if not word or word.isspace():
            if prefix:
                phrases.append(prefix)
                prefix = ""
            phrases.append(word)
            last = None
            continue
        if prefix:
            word, prefix = prefix + word, ""
            joined = False
        else:
            joined = last is not None and joins(phrases[-1], last, word)
        if joined:
            phrases[-1] += word
        elif word in JA_PREFIXES:
            prefix = word
            continue
        else:
            phrases.append(word)
        last = word
    if prefix:
        phrases.append(prefix)
    return phrases


def joins(phrase, last, word):
    """Whether `word` stays on the phrase before it, which ends with the word `last`."""
    if all(hiragana(char) for char in word):
        if word in JA_FUNCTION_WORDS:
            return True
        if word in JA_SURU and (kanji(last[-1]) or katakana(last[-1])):
            return True
        if word in JA_AFTER_TE and phrase[-1] in "てで":
            return True
        return False
    if last[-1].isdigit() and (kanji(word[0]) or katakana(word[0])):
        return True
    if all(katakana(char) for char in word) and katakana(last[-1]):
        return True
    return all(kanji(char) for char in word) and all(kanji(char) for char in last)


def raw_pieces(paragraph, words=None, language=None):
    """[[text, gap], ...]: the pieces of one paragraph before the line-breaking rules. `gap` is what stands before the
    piece: None for the first, " " for a space (dropped at a line break) and "" when it follows directly. `words` are the
    helper's word boundaries of this paragraph (strings that make it up in order), or None."""
    if words is None:
        return fine_pieces(paragraph, split_unspaced=False)
    if "".join(words) != paragraph:
        raise ValueError("文字の区切りの結果が、キャプションの文と合いません（描画の補助プログラムの不具合です）。")
    units = japanese_phrases(words) if is_japanese(language) else list(words)
    pieces, gap = [], None
    for unit in units:
        if not unit:
            continue
        if unit.isspace() and all(char in SPACES for char in unit):
            if pieces:
                gap = " "
            continue
        if pieces and gap == "" and not breaks_between(pieces[-1][0][-1], unit[0]):
            pieces[-1][0] += unit
            continue
        pieces.append([unit, gap if pieces else None])
        gap = ""
    return pieces


def breaks_between(before, after):
    """Whether a word boundary between these two characters is a place a line may break: only where one of them is of a
    script written without spaces, and never before a combining mark."""
    if mark(after) or before in JOIN_NEXT or after in JOIN_PREVIOUS:
        return False
    return set_one_by_one(before) or set_one_by_one(after) or unspaced(before) or unspaced(after)


def fine_pieces(text, split_unspaced=True):
    """The smallest pieces of a text: each Chinese or Japanese character, each character of Thai, Lao, Khmer or Burmese
    with its marks (when `split_unspaced`), and each run of another script; spaces separate them as in raw_pieces."""
    pieces, gap, word = [], None, ""

    def push(piece):
        nonlocal gap
        pieces.append([piece, gap if pieces else None])
        gap = ""

    for char in text:
        if char in SPACES:
            if word:
                push(word)
                word = ""
            if pieces:
                gap = " "
        elif set_one_by_one(char):
            if word:
                push(word)
                word = ""
            push(char)
        elif split_unspaced and unspaced(char):
            if word and unspaced(word[-1]) and (mark(char) or word[-1] in JOIN_NEXT or char in JOIN_PREVIOUS):
                word += char
            else:
                if word:
                    push(word)
                word = char
        else:
            if split_unspaced and word and unspaced(word[-1]) and not mark(char):
                push(word)
                word = ""
            word += char
    if word:
        push(word)
    return pieces


def parts(piece):
    """A piece broken into its characters, with the line-breaking rules applied: [(text, gap), ...]. One part when it
    cannot be broken (a word of a spaced script)."""
    return glue(fine_pieces(piece))


def glue(pieces):
    """The pieces with the Japanese line-breaking rules applied: a piece is joined to the one before it when the line may
    not break between them. A space between them stays inside the joined piece."""
    joined = []
    for text, gap in pieces:
        if joined:
            before = joined[-1][0]
            if (text[0] in NO_START or before[-1] in NO_END
                    or (text[0] == before[-1] and text[0] in TOGETHER)):
                joined[-1][0] = before + (gap or "") + text
                continue
        joined.append([text, gap])
    return [(text, gap) for text, gap in joined]


def split_paragraphs(text):
    """The paragraphs of a caption: a line break written into it starts a new one."""
    return str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")


def paragraphs(text, words=None, language=None):
    """[[(piece, gap), ...], ...]: one list per paragraph. `words` maps each paragraph to the helper's word boundaries
    (None: the boundaries are not known, and Chinese and Japanese break between any two characters)."""
    return [glue(raw_pieces(part, None if words is None or not part else words[part], language))
            for part in split_paragraphs(text)]


def piece_texts(text, words=None, language=None):
    """Every piece text of a caption once, in order, and the parts of each piece that can be broken: what the helper is
    asked to measure."""
    seen, order = set(), []
    for paragraph in paragraphs(text, words, language):
        for piece, _ in paragraph:
            broken = parts(piece)
            for found in [piece, *(part for part, _ in broken)] if len(broken) > 1 else [piece]:
                if found not in seen:
                    seen.add(found)
                    order.append(found)
    return order


def wrap(blocks, widths, space, limit):
    """The lines of `blocks` (the output of `paragraphs`) at `limit` pixels, filled greedily, or None when a piece wider
    than the limit cannot be broken into parts that fit. A piece is broken into its parts only when it alone is wider than
    a whole line. `widths` maps a piece and each of its parts to its width and `space` is a space's width."""
    lines = []
    for paragraph in blocks:
        current, used = None, 0.0
        queue = list(paragraph)
        index = 0
        while index < len(queue):
            piece, gap = queue[index]
            index += 1
            width = widths[piece]
            if width > limit:
                broken = parts(piece)
                if len(broken) < 2:
                    return None
                queue[index:index] = [(broken[0][0], gap), *broken[1:]]
                continue
            if current is None:
                current, used = piece, width
                continue
            extra = (space if gap == " " else 0.0) + width
            if used + extra > limit:
                lines.append(current)
                current, used = piece, width
            else:
                current += (gap or "") + piece
                used += extra
        lines.append(current or "")
    return lines


def widest_piece(blocks, widths, limit=math.inf):
    """The narrowest line width that breaks no piece that fits in `limit`: the widest such piece, or for a piece wider
    than `limit`, its widest part."""
    found = 0.0
    for paragraph in blocks:
        for piece, _ in paragraph:
            width = widths[piece]
            if width > limit:
                width = max(widths[part] for part, _ in parts(piece))
            found = max(found, width)
    return found


def balanced(blocks, widths, space, limit):
    """The lines at the narrowest width that still gives as few lines as `limit` does, so that the lines come out of
    similar length instead of a full line and a short one. The width never goes below a piece that fits in `limit`, so a
    phrase that is whole at `limit` stays whole. None when the text does not fit at `limit`."""
    lines = wrap(blocks, widths, space, limit)
    if lines is None or len(lines) < 2:
        return lines
    count = len(lines)
    low, high = widest_piece(blocks, widths, limit), float(limit)
    for _ in range(24):
        middle = (low + high) / 2
        trial = wrap(blocks, widths, space, middle)
        if trial is not None and len(trial) <= count:
            high = middle
        else:
            low = middle
    return wrap(blocks, widths, space, high)


def unbreakable(blocks, widths, limit):
    """What no line break can split and is wider than `limit`: a word of a spaced script, a glued group, or a part of a
    broken phrase."""
    found = []
    for paragraph in blocks:
        for piece, _ in paragraph:
            if widths[piece] > limit:
                found += [part for part, _ in parts(piece) if widths[part] > limit]
    return found


def candidate_sizes(start, floor, step=2):
    """Font sizes in whole pixels from `start` down to `floor`, `floor` always included."""
    sizes = list(range(start, floor, -step))
    if not sizes or sizes[-1] != floor:
        sizes.append(floor)
    return [size for size in sizes if size >= floor]


def line_x(width, line_width, margin, align, rtl):
    """Where a line of `line_width` starts on a picture `width` wide, with `margin` on each side."""
    if align == "center":
        return (width - line_width) / 2
    return width - margin - line_width if rtl else margin


def gradient_line(width, height, angle):
    """(start, end) of a linear gradient across a width x height picture at `angle` degrees, read as CSS reads it: 0 is
    towards the top, 90 towards the right, 180 towards the bottom, and the line is long enough that both corners on its
    ends get the end colours."""
    radians = math.radians(angle)
    dx, dy = math.sin(radians), -math.cos(radians)
    length = abs(width * dx) + abs(height * dy)
    cx, cy = width / 2, height / 2
    return (cx - dx * length / 2, cy - dy * length / 2), (cx + dx * length / 2, cy + dy * length / 2)


def gradient_range(start, end, rect):
    """The smallest and largest position (0 to 1) along the gradient line that a rectangle (x, y, w, h) covers."""
    (sx, sy), (ex, ey) = start, end
    vx, vy = ex - sx, ey - sy
    length = vx * vx + vy * vy
    x, y, w, h = rect
    corners = [(x, y), (x + w, y), (x, y + h), (x + w, y + h)]
    positions = [min(1.0, max(0.0, ((px - sx) * vx + (py - sy) * vy) / length)) if length else 0.0 for px, py in corners]
    return min(positions), max(positions)
