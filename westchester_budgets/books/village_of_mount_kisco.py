"""Mount Kisco's older books show the same tables as its newer ones, but do not say which letters they show.

The book for 2018-19 draws most of its letters as shapes, and numbers them anew on every page, in the order in which they
first appear. So each shape is compared with the letters of Helvetica, which are nearly those of Arial.

The books before it are scans. Their print is sharp, but in type this small text recognition often takes a 1 for a 4 and leaves
out figures. So the amounts, years and account codes are read again from the picture, digit by digit, by comparing each
digit with those of Helvetica and then with the clearest digits of the book itself. The names stay as text recognition read them.

The text found either way is written into a copy of the book, where it stands on the page, and the shared reader reads
that. A wrong digit cannot go unnoticed: the lines must add up to the printed totals.
"""
from __future__ import annotations

import bisect
import functools
import re

import numpy as np
import pymupdf

from .. import municipal_pdf
from ..municipal_pdf import parse_amount

LETTERS = "".join(map(chr, range(33, 127))) + "\u2019"
SHAPE_FONTS = ("helv", "hebo")  # Helvetica, plain and bold
SIZE = 48  # points; how large the shapes are drawn to be compared
ALIKE = 0.6  # the most ink, as a share of a letter's own, by which a shape may differ from it
FEWEST_PAGES = 20
TABLE = re.compile(r"\bBUD\W?40|Budget Preparation Publication|Account Table")
CAPITAL_I = re.compile("(?<=[A-Z])l|l(?=[A-Z])")  # the two letters are the same shape in bold print
WORD_GAP = 0.2  # of the letter size; letters further apart than this belong to two words


def _drawn(draw) -> bytes:
    """The picture of one shape, drawn at a fixed place."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=SIZE * 1.5, height=SIZE * 1.5)
        draw(doc, page)
        return page.get_pixmap(colorspace="gray").samples


@functools.cache
def _alphabet() -> list[tuple[str, bytes]]:
    at = (SIZE / 4, SIZE * 1.1)
    return [(c, _drawn(lambda doc, page: page.insert_text(at, c, fontsize=SIZE, fontname=font))) for font in SHAPE_FONTS for c in LETTERS]


@functools.cache
def letter(shape: bytes) -> str:
    """The letter that a shape looks most like. The shape is a glyph of a Type 3 font: lines and curves, one unit to the letter size."""
    _, begins, outline = shape.partition(b" d1")  # before it stand only the width and the box
    if not begins or not re.search(rb"\b(f|f\*|F)\b", outline):
        return " "

    def draw(doc, page):
        page.insert_text((0, 0), " ")  # gives the page a content stream
        doc.update_stream(page.get_contents()[0], b"q %d 0 0 %d %f %f cm " % (SIZE, SIZE, SIZE / 4, SIZE * 0.4) + outline + b"\nQ")

    picture = _drawn(draw)
    off, ink, best = min((sum(abs(a - b) for a, b in zip(picture, other)), sum(255 - b for b in other), c) for c, other in _alphabet())
    return best if off <= ALIKE * ink else "\ufffd"


def _letters(doc, page) -> dict[str, dict[int, str]]:
    """The letters by their number, for every font on the page that consists of shapes."""
    out = {}
    for xref, _, kind, name, *_ in page.get_fonts():
        if kind != "Type3":
            continue
        shapes, encoding = ({}, "")
        if m := re.search(r"/CharProcs (\d+) 0 R", doc.xref_object(xref)):
            shapes = dict(re.findall(r"/(\S+) (\d+) 0 R", doc.xref_object(int(m[1]))))
        if m := re.search(r"/Encoding (\d+) 0 R", doc.xref_object(xref)):
            encoding = doc.xref_object(int(m[1]))
        numbers, number = {}, 0
        for part in re.search(r"/Differences \[(.*?)\]", encoding, re.S)[1].split() if "/Differences" in encoding else ():
            if part[0] == "/":
                if part[1:] in shapes:
                    numbers[number] = letter(doc.xref_stream(int(shapes[part[1:]])))
                number += 1
            else:
                number = int(part)
        out[name] = numbers
    return out


def words(letters: list[tuple[str, float, float]], size: float) -> list[tuple[float, float, str]]:
    """(x, y, word) from letters with their starting points, in reading order. Letters of a word follow each other closely."""
    out, end, line = [], None, None
    for c, x, y in letters:
        if c.isspace():
            end = None
            continue
        if end is None or abs(y - line) > 1 or not -0.5 * size < x - end < WORD_GAP * size:
            out.append([x, y, ""])
        out[-1][2] += c
        end, line = x + pymupdf.get_text_length(c, "helv", size), y
    return [(x, y, CAPITAL_I.sub("I", word)) for x, y, word in out]


def with_letters(doc) -> bytes:
    """A copy of the book in which every page holds its words as plain text, upright."""
    with pymupdf.open() as book:
        for page in doc:
            fonts = _letters(doc, page)
            copy = book.new_page(width=page.rect.width, height=page.rect.height)
            for span in page.get_texttrace():
                known = fonts.get(span["font"])
                letters = []
                for code, number, origin, _ in span["chars"]:
                    at = pymupdf.Point(origin) * page.rotation_matrix
                    letters.append((chr(code) if known is None else known.get(number, " "), at.x, at.y))
                for x, y, word in words(letters, span["size"]):
                    copy.insert_text((x, y), word, fontsize=span["size"], fontname="helv")
        return book.tobytes()


DPI = 200  # as the books were scanned, so the sizes below are in dots of the scan
HEIGHT, WIDTH = 16, 12  # every digit is stretched to this many squares before it is compared
DIGITS = "0123456789()"
FIGURE = re.compile(r"\(?\d{1,3}(,\d{3})*\.\d\d\)?|\d{4}|\d{3}\.\d{4}\.\d{4}(\.\d{4})?")
CODE = re.compile(r"\d{3}\.\d{4}\.")
MISREAD_CODE = re.compile(r"^\d{3}[.,]\d{4}[.,]\d{4}([.,]\d{4})?$")
YEAR = re.compile(r"20\d\d")
WITH_CENTS = re.compile(r"\d\.\d\d\)?$")
SPECK = 5  # a smaller patch of ink is dirt, a point, or too small to matter
POINT = 15.4  # digits stand 12 dots apart, or 18 with a point or comma between them
CLEAR, SURE = 0.2, 0.05  # how much a digit may differ from a model, and by how much it must be nearer to it than to any other
DOUBT = 0.03  # a digit whose lead over the next one is smaller could be either
WORST = 0.33  # a digit that differs more than this from every model is not read
Blob = tuple[int, int, int, int, list[tuple[int, int, int]]]  # x0, y0, x1, y1 and the runs of ink: (row, from, to)


def _ink(pix) -> np.ndarray:
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width] < 128


def mended(ink: np.ndarray) -> np.ndarray:
    """The picture without the gaps, one dot high, that the scanner left in some letters."""
    wide = ink.copy()
    wide[:, 1:] |= ink[:, :-1]
    wide[:, :-1] |= ink[:, 1:]
    out = ink.copy()
    out[1:-1] |= ink[:-2] & wide[2:] | wide[:-2] & ink[2:]
    return out


def _bounds(runs) -> Blob:
    return min(a for _, a, _ in runs), min(y for y, *_ in runs), max(b for *_, b in runs), max(y for y, *_ in runs) + 1, runs


def blobs(ink: np.ndarray) -> list[Blob]:
    """The connected patches of ink, without specks."""
    edges = np.zeros((ink.shape[0], ink.shape[1] + 2), np.int8)
    edges[:, 1:-1] = ink
    rows, at = np.nonzero(np.diff(edges, axis=1))
    parent: list[int] = []

    def top(i):
        while parent[i] != i:
            i = parent[i] = parent[parent[i]]
        return i

    runs, above, here, row = [], [], [], -2
    for y, a, b in zip(rows[::2].tolist(), at[::2].tolist(), at[1::2].tolist()):
        if y != row:
            above, here, first, row = here if y == row + 1 else [], [], 0, y
        i = len(parent)
        parent.append(i)
        runs.append((y, a, b))
        here.append((a, b, i))
        while first < len(above) and above[first][1] < a:
            first += 1
        for start, _, other in above[first:]:
            if start > b:
                break
            low, high = sorted((top(i), top(other)))
            parent[high] = low
    patches: dict[int, list] = {}
    for i, run in enumerate(runs):
        patches.setdefault(top(i), []).append(run)
    return [_bounds(p) for p in patches.values() if len(p) > 2 and sum(b - a for _, a, b in p) >= SPECK]


def _is_digit(b: Blob) -> bool:
    return 13 <= b[3] - b[1] <= 21 and 3 <= b[2] - b[0] <= 16


def _digits(found: list[Blob]) -> list[Blob]:
    """The patches of the size of a digit. Two that touch are cut apart, and pieces of a broken one are put together."""
    whole, pieces = [], []
    for b in found:
        wide, high = b[2] - b[0], b[3] - b[1]
        if _is_digit(b):
            whole.append(b)
        elif 13 <= high <= 17 and 17 <= wide <= 27:
            ink = [sum(p <= x < q for _, p, q in b[4]) for x in range(b[0], b[2])]
            cut = b[0] + min(range(wide // 2 - 3, wide // 2 + 4), key=ink.__getitem__)
            whole += [_bounds([(y, p, min(q, cut)) for y, p, q in b[4] if p < cut]), _bounds([(y, max(p, cut), q) for y, p, q in b[4] if q > cut])]
        elif high <= 17 and wide <= 14 and max(high, wide) >= 4:
            pieces.append(b)
    whole.sort(key=lambda b: b[0])
    for piece in pieces:
        start = bisect.bisect_left(whole, piece[0] - 20, key=lambda b: b[0])
        for i, b in enumerate(whole[start:], start):
            if b[0] > piece[2] + 2:
                whole.insert(i, piece)
                break
            if b[0] - 10 < piece[0] < b[2] + 2 and min(b[2], piece[2]) - max(b[0], piece[0]) >= -1:
                joined = _bounds(b[4] + piece[4])
                if joined[3] - joined[1] <= 17 and joined[2] - joined[0] <= 14:
                    whole[i] = joined
                    break
        else:
            whole.append(piece)
    return [b for b in whole if _is_digit(b)]


def figures(ink: np.ndarray) -> list[list[Blob]]:
    """Digits that stand together, from left to right."""
    out: list[list[Blob]] = []
    for b in sorted(_digits(blobs(mended(ink))), key=lambda b: b[0]):
        for group in reversed(out):
            before = group[-1]
            if 8 < b[0] + b[2] - before[0] - before[2] < 46 and b[0] - before[2] < 17 and abs(b[1] + b[3] - before[1] - before[3]) <= 8:
                group.append(b)
                break
        else:
            out.append([b])
    return [group for group in out if len(group) > 2]


@functools.cache
def _shares(size: int, squares: int) -> np.ndarray:
    """How much of each dot falls in each square when this many dots are stretched over that many squares."""
    return np.eye(size, dtype=np.float32).repeat(squares, axis=0).reshape(squares, size, size).mean(axis=1)


def _model(b: Blob, ink: np.ndarray) -> np.ndarray:
    """A digit as it was scanned, stretched to a fixed size, and after it how wide it is for its height."""
    high, wide = b[3] - b[1], b[2] - b[0]
    picture = np.zeros((high, wide), np.float32)
    for y, p, q in b[4]:
        picture[y - b[1], p - b[0]:q - b[0]] = ink[y, p:q]
    # A single dot above or below a digit is dirt, and would shift the rest.
    picture = picture[int(picture[0].sum() < 2):high - int(picture[-1].sum() < 2)]
    high, wide = picture.shape
    even = _shares(high, HEIGHT) @ picture @ _shares(wide, WIDTH).T
    return np.append(even.ravel(), 0.5 * HEIGHT * WIDTH * wide / high)


@functools.cache
def _printed_digits() -> list[tuple[str, np.ndarray]]:
    out = []
    for font in SHAPE_FONTS:
        for c in DIGITS:
            with pymupdf.open() as doc:
                page = doc.new_page(width=60, height=60)
                page.insert_text((10, 40), c, fontsize=32, fontname=font)
                ink = _ink(page.get_pixmap(dpi=DPI, colorspace="gray"))
                out.append((c, _model(max(blobs(ink), key=lambda b: len(b[4])), ink)))
    return out


def nearest(shapes: np.ndarray, models) -> list[tuple[str, float, str, float]]:
    """For each shape the digit that it looks most like, how much it differs from it, the next digit, and how much more it differs from that."""
    names = np.array([c for c, _ in models])
    off = np.stack([np.abs(shapes - m).sum(axis=1) for _, m in models], axis=1) / (HEIGHT * WIDTH)
    each = np.stack([off[:, names == c].min(axis=1) for c in DIGITS], axis=1)
    order = np.argsort(each, axis=1)[:, :2]
    return [(DIGITS[i], float(row[i]), DIGITS[j], float(row[j] - row[i])) for row, (i, j) in zip(each, order)]


def punctuate(digits: str, middles: list[float]) -> str:
    """The digits with points and commas where they stand further apart. Three groups of 3, 4 and 4 are an account code."""
    groups = [""]
    for i, c in enumerate(digits):
        if i and c != ")" and digits[i - 1] != "(" and middles[i] - middles[i - 1] > POINT:
            groups.append("")
        groups[-1] += c
    if [len(g) for g in groups[:3]] == [3, 4, 4]:
        return ".".join(groups)
    return ".".join(filter(None, (",".join(groups[:-1]), groups[-1])))


def agreed(found: list[tuple[str, float, str, float]], recognized: str) -> str:
    """The digits read, but a doubtful one as text recognition has it, if that found as many digits here."""
    other = re.sub(r"[^\d()]", "", recognized)
    out = ""
    for i, (digit, off, following, lead) in enumerate(found):
        second = other[i] if len(other) == len(found) else ""
        out += second if second and (off > WORST or lead < DOUBT and second == following) else digit if off <= WORST else "?"
    return out


def _middles(group: list[Blob]) -> list[float]:
    return [(b[0] + b[2]) / 2 for b in group]


def _own_digits(pages, models) -> list[tuple[str, np.ndarray]]:
    """The averages of the clearest digits of the book, plain and bold, as more models."""
    clear: dict[tuple[str, bool], list[np.ndarray]] = {}
    plain, bold = models[:len(DIGITS)], models[len(DIGITS):]
    for groups in pages:
        for group, shapes in groups:
            found = nearest(shapes, models)
            if FIGURE.fullmatch(punctuate(agreed(found, ""), _middles(group))):
                darker = sum(a[1] > b[1] for a, b in zip(nearest(shapes, plain), nearest(shapes, bold))) > len(group) / 2
                for shape, (c, off, _, lead) in zip(shapes, found):
                    if off < CLEAR and lead > SURE:
                        clear.setdefault((c, darker), []).append(shape)
    return [(c, np.mean(seen, axis=0)) for (c, _), seen in clear.items() if len(seen) >= 5]


def _on(word, box) -> bool:
    """Whether a recognized word stands where a figure does."""
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return word[1] < y < word[3] and (word[0] - 2 < x < word[2] + 2 or box[0] - 2 < (word[0] + word[2]) / 2 < box[2] + 2)


def rows_of(figures_read: list[tuple]) -> list[list[tuple]]:
    """The figures of each row. On a page that lies at an angle each stands a little higher or lower than the one before."""
    rows: list[list[tuple]] = []
    for f in sorted(figures_read):
        row = next((r for r in rows if abs(r[-1][1] - f[1]) < 3), None)
        if row is None:
            rows.append(row := [])
        row.append(f)
    return rows


def straightened(figures_read: list[tuple], others: list[tuple]) -> list[tuple]:
    """All words of a page as if it lay straight, with the figures of a row at exactly the same height."""
    rows = rows_of(figures_read)
    tilts = sorted((r[-1][1] - r[0][1]) / (r[-1][0] - r[0][0]) for r in rows if r[-1][0] - r[0][0] > 200)
    tilt = tilts[len(tilts) // 2] if tilts else 0
    moved = [(x0, y0 - tilt * x0, x1, y1 - tilt * x0, text) for x0, y0, x1, y1, text in others]
    for row in rows:
        x, y0, _, y1, _ = row[0]
        moved += [(f[0], y0 - tilt * x, f[2], y1 - tilt * x, f[4]) for f in row]
    return moved


def merged(recognized: list[tuple], read_again: list[tuple]) -> list[tuple]:
    """The words of a page, (x0, y0, x1, y1, text): the figures read again, and what text recognition found beside them.

    The last column under a year is always the adopted budget, so it gets that name where the heading was misread.
    """
    amounts = [f for f in read_again if WITH_CENTS.search(f[4]) and not CODE.match(f[4])]
    codes = [f for f in read_again if CODE.match(f[4])]
    years = [f for f in read_again if YEAR.fullmatch(f[4])]
    left = min((f[0] for f in amounts), default=1e9) - 3
    edge = max((f[2] for f in amounts), default=1e9) + 75  # past the change in percent, the last column
    top = min((f[1] for f in codes + amounts), default=1e9) - 3
    heading = max((f[3] for f in years), default=0) + 25  # its three lines end here
    margin = min((f[0] for f in codes), default=0)
    out = []
    if years and len(amounts) > 7:
        x0, _, x1, y1, _ = max(years, key=lambda f: f[2])
        out.append((x0, y1 + 1, x1, y1 + 7, "ADOPT"))
    names = [w[1] for w in recognized if w[4] == "Dept" and not any(o[4] == "Total" and abs(o[1] - w[1]) < 4 for o in recognized)]
    for word in recognized:
        if any(_on(word, f) for f in read_again) or not (word[4] in ("-", "/") or re.search(r"[A-Za-z\d&]", word[4])):
            continue
        text = MISREAD_CODE.sub(lambda m: m[0].replace(",", "."), word[4])
        beside = word[0] + word[2] > 2 * left and not any(abs(word[1] - y) < 4 for y in names)  # a department's name can be long
        if word[1] > heading and not re.search(r"[A-Z\d&/-]", text) or word[0] > edge:
            continue  # the tables are printed in capitals, and nothing is printed at the edge of the page
        if word[3] > top and (beside and not (WITH_CENTS.search(text) and parse_amount(text) is not None) or word[2] < margin):
            continue  # dirt, or the rule above a total, read as letters
        out.append((*word[:4], text))
    return straightened(read_again, out)


def with_figures(doc, copy) -> bytes:
    """The copy of a scanned book that has text, with its figures read again from the pictures."""
    tables = [n for n, page in enumerate(copy) if TABLE.search(page.get_text())]
    pages = {}
    for n in tables:
        ink = _ink(doc[n].get_pixmap(dpi=DPI, colorspace="gray"))
        pages[n] = [(group, np.stack([_model(b, ink) for b in group])) for group in figures(ink)]
    models = _printed_digits()
    models = models + _own_digits(pages.values(), models)
    with pymupdf.open() as book:
        for n, page in enumerate(copy):
            new = book.new_page(width=page.rect.width, height=page.rect.height)
            recognized, read_again = sorted((w[:5] for w in page.get_text("words")), key=lambda w: w[0]), []
            for group, shapes in pages.get(n, []):
                found = nearest(shapes, models)
                if re.fullmatch(r"\?+\d{4}", agreed(found, "")):  # a department's number, with letters of the word "Dept" before it
                    group, found = group[-4:], found[-4:]
                box = [v * 72 / DPI for v in _bounds([r for b in group for r in b[4]])[:4]]
                there = "".join(w[4] for w in recognized if _on(w, box))
                text = punctuate(agreed(found, there), _middles(group))
                if FIGURE.fullmatch(text) and (not text.isdigit() or sum(c.isdigit() for c in there) > 2):  # not a word of four letters
                    read_again.append((*box, text))
            for x0, y0, x1, y1, text in merged(recognized, read_again):
                size = 8 if FIGURE.fullmatch(text) else (x1 - x0) / max(pymupdf.get_text_length(text, "helv", 1), 0.1)
                new.insert_text((x1 - pymupdf.get_text_length(text, "helv", size), (y0 + y1) / 2 + 3), text, fontsize=size, fontname="helv")
        return book.tobytes()


def read(path, year: str, scan) -> municipal_pdf.MunicipalBudget | None:
    with pymupdf.open(path) as doc:
        if sum(any(f[2] == "Type3" for f in page.get_fonts()) for page in doc) >= FEWEST_PAGES:
            return municipal_pdf.read(with_letters(doc), year)
        if scan is None:
            return None
        with pymupdf.open(scan) as copy:
            budget = municipal_pdf.read(with_figures(doc, copy), year)
        if budget:
            budget.scanned = True
        return budget
