"""Finding a button's text among the boxes OCR read.

A match is the wanted words, in order, as whole words somewhere in the text,
ignoring case, punctuation and spacing:
  - "Play" matches "Play", "PLAY!" and "Play Now", but not "Replay" or "Players"
  - "Summer Event" matches "SummerEvent", "Summer Event NEW" and the two boxes
    "Summer" + "Event" read side by side on one line

Spacing is ignored because OCR often drops or adds a space ("SummerEvent"),
and boxes are joined because it sometimes splits one phrase into several.

A loose match also lets OCR get some letters wrong, 1 per 4 letters
(typos_allowed): "Play" matches "lay" or "Plav", but still not "Replay", as
the words must still be whole. Words of 3 letters or fewer must be exact.
It's for small places already known to hold the text (a saved spot), where a
misread is likelier than a different word. Across a whole window, one wrong
letter would match too much ("Play" would match "Pay").

Text with no letters or digits at all, like a "?" button, has no words to
match, so it matches a box that reads exactly those symbols instead.
"""
import re
import unicodedata

from macroapp.vision.area import Area, AreaType

_WORD = re.compile(r"\w+")
MAX_LINE_BOXES = 8  # boxes joined into one line, at most


def squash(text):
    """`text`'s words run together, lowercase: "Summer Event!" -> "summerevent"."""
    return "".join(_WORD.findall(text.casefold()))


def next_box(box, boxes):
    """The box just right of `box` on the same line, or None."""
    best, best_gap = None, None
    for other in boxes:
        if other is box:
            continue
        height = max(box.h, other.h)
        same_line = abs(other.center[1] - box.center[1]) <= height / 2
        gap = other.x - (box.x + box.w)
        if same_line and -height / 2 <= gap <= height * 1.5 and (best is None or gap < best_gap):
            best, best_gap = other, gap
    return best


def _line_from(box, boxes):
    """`box` and the boxes following it to the right on its line."""
    line = [box]
    while len(line) < MAX_LINE_BOXES:
        following = next_box(line[-1], boxes)
        if following is None or following in line:
            break
        line.append(following)
    return line


def _x_at(box, char_index):
    """Roughly where character `char_index` of a box's text is on screen,
    assuming every character is the same width."""
    return box.x + round(box.w * char_index / max(len(box.content), 1))


def typos_allowed(target):
    """How many letters a loose match of squashed `target` may get wrong."""
    return len(target) // 4


def find_phrase(boxes, wanted, loose=False):
    """Every place `boxes` read `wanted` (see the module docstring), as Areas
    around just the matched words, with them in `content`. Empty if none.
    With `loose`, closest first: exact matches before ones with typos."""
    target = squash(wanted)
    if not target:
        return _symbols(boxes, wanted)
    allowed = typos_allowed(target) if loose else 0

    found = []  # (typos, area)
    for start_box in boxes:
        # every word on the line from here, with the box and characters it came from
        words = [(m.group().casefold(), box, m.start(), m.end())
                 for box in _line_from(start_box, boxes)
                 for m in _WORD.finditer(box.content)]
        for first in range(len(words)):
            if words[first][1] is not start_box:
                break  # runs starting in later boxes are found from those boxes
            joined, best = "", None
            for last in range(first, len(words)):
                joined += words[last][0]
                if len(joined) > len(target) + allowed or \
                        (not allowed and not target.startswith(joined)):
                    break  # can't become a match any more: stop early
                typos = _typos(joined, target, allowed)
                if typos <= allowed and (best is None or typos < best[0]):
                    best = (typos, _area(words[first:last + 1]))
            if best is not None:
                found.append(best)
    found.sort(key=lambda match: match[0])  # stable: same-typo matches keep their order
    return [area for _, area in found]


def _typos(a, b, limit):
    """How many letters to add, remove or change to turn `a` into `b`
    (Levenshtein distance), or limit + 1 once it's sure to be more than limit."""
    if a == b:
        return 0
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        if min(current) > limit:
            return limit + 1
        previous = current
    return previous[-1]


def _symbols(boxes, wanted):
    """The boxes that read exactly `wanted`, spaces aside, for text with no
    words in it like "?". OCR sometimes reads the full-width "？": NFKC turns
    that into "?"."""
    def plain(text):
        return "".join(unicodedata.normalize("NFKC", text).split())

    target = plain(wanted)
    if not target:
        return []
    return [box for box in boxes if plain(box.content) == target]


def _area(run):
    """An Area around a run of matched words: whole boxes in the middle, and
    only the matched part of the first and last box."""
    _, first_box, first_start, _ = run[0]
    _, last_box, _, last_end = run[-1]
    boxes = []
    for _, box, _, _ in run:
        if box not in boxes:
            boxes.append(box)
    left = _x_at(first_box, first_start)
    right = _x_at(last_box, last_end)
    top = min(b.y for b in boxes)
    bottom = max(b.y + b.h for b in boxes)
    text = " ".join(word_box.content[start:end] for _, word_box, start, end in run)
    return Area(text, left, top, max(right - left, 1), bottom - top, AreaType.READABLE, text)
