"""Where a caption may break into lines, and the lines it breaks into at a given width. Standard library only.

Nothing here measures text: the widths come from the drawing helper (compose_render.swift, through compose.py), so this
module only decides, and the unit tests can run it on any machine.

How a caption is cut into pieces that are never split:
  - a run of letters, digits and other characters that are not set one by one (Latin, Cyrillic, Greek, Hangul, Arabic,
    Hebrew, Thai and the rest) is one piece, so a word is never broken and never hyphenated;
  - a Chinese or Japanese character (kana, kanji, CJK punctuation, full-width forms) is a piece of its own, so a line may
    break between any two of them, as Japanese and Chinese text does;
  - spaces separate pieces; at a line break the space is dropped.
Japanese line-breaking rules (行頭禁則・行末禁則) then glue pieces together: a piece that starts with a character that may
not begin a line (。、」ー っ and the like) stays on the line before it, and a piece that ends with a character that may not
end a line (「（ and the like) goes down with the piece after it. Two dots of an ellipsis (……) or two dashes (——) stay
together. The sets are StoreGate's own reading of the usual rules (JIS X 4051 lists the classes), not a store rule.

Thai, Lao, Khmer and Burmese have no spaces between words and need a dictionary to break; this module does not have one,
so a run of them is one piece and is never broken. Write the line breaks into the caption (a newline) for those languages.
A line break written into the caption is always kept."""
import math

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


def set_one_by_one(char):
    """Whether a line may break before and after this character on its own: kana, CJK ideographs, CJK punctuation and
    the full-width forms."""
    code = ord(char)
    return (0x3000 <= code <= 0x30FF or 0x31F0 <= code <= 0x31FF or 0x3400 <= code <= 0x4DBF
            or 0x4E00 <= code <= 0x9FFF or 0xF900 <= code <= 0xFAFF or 0xFE30 <= code <= 0xFE4F
            or 0xFF01 <= code <= 0xFF9F or 0x20000 <= code <= 0x3FFFF)


def is_rtl(language):
    return str(language).replace("_", "-").split("-")[0].lower() in RTL_LANGUAGES


def raw_pieces(paragraph):
    """[[text, gap], ...]: the pieces of one paragraph before the line-breaking rules. `gap` is what stands before the
    piece: None for the first, " " for a space (dropped at a line break) and "" when it follows directly."""
    pieces, gap, word = [], None, ""

    def push(text):
        nonlocal gap
        pieces.append([text, gap if pieces else None])
        gap = ""

    for char in paragraph:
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
        else:
            word += char
    if word:
        push(word)
    return pieces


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


def paragraphs(text):
    """[[(piece, gap), ...], ...]: one list per paragraph (a line break written into the caption starts a new one)."""
    return [glue(raw_pieces(part)) for part in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")]


def piece_texts(text):
    """Every piece text of a caption once, in order: what the helper is asked to measure."""
    seen, order = set(), []
    for paragraph in paragraphs(text):
        for piece, _ in paragraph:
            if piece not in seen:
                seen.add(piece)
                order.append(piece)
    return order


def wrap(blocks, widths, space, limit):
    """The lines of `blocks` (the output of `paragraphs`) at `limit` pixels, filled greedily, or None when one piece alone
    is wider than the limit (it is never split). `widths` maps a piece to its width and `space` is a space's width."""
    lines = []
    for paragraph in blocks:
        current, used = None, 0.0
        for piece, gap in paragraph:
            width = widths[piece]
            if width > limit:
                return None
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


def widest_piece(blocks, widths):
    return max((widths[piece] for paragraph in blocks for piece, _ in paragraph), default=0.0)


def balanced(blocks, widths, space, limit):
    """The lines at the narrowest width that still gives as few lines as `limit` does, so that the lines come out of
    similar length instead of a full line and a short one. None when the text does not fit at `limit`."""
    lines = wrap(blocks, widths, space, limit)
    if lines is None or len(lines) < 2:
        return lines
    count = len(lines)
    low, high = widest_piece(blocks, widths), float(limit)
    for _ in range(24):
        middle = (low + high) / 2
        trial = wrap(blocks, widths, space, middle)
        if trial is not None and len(trial) <= count:
            high = middle
        else:
            low = middle
    return wrap(blocks, widths, space, high)


def unbreakable(blocks, widths, limit):
    """The pieces wider than `limit`: a word or a glued group that no line break can split."""
    return [piece for paragraph in blocks for piece, _ in paragraph if widths[piece] > limit]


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
