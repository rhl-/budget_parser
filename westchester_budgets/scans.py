"""Turns scanned budget books into PDFs with text, so that the same readers and the same checks work on them.

Tesseract reads the picture of each page that has no text. A misread digit cannot reach the site unnoticed:
the lines of a scanned book must add up to its printed totals, like those of any other book.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pymupdf

PRODUCER = "westchester_budgets scans"  # marks the copies, so that readers know the text was recognized
TWICE = "pages that did not add up were read twice"
DPI = 300
# How a page that does not add up is read again: at which size, and whether the ruled lines are wiped out first.
SECOND = ((400, True), (300, False), (400, False), (240, True))
SENSE = 0.3  # a page with a smaller share of words and figures may be sideways
RULE = 0.2  # inches; a dark run this long is a ruled line, not part of a letter
ENOUGH_TEXT = 60  # characters; a scanned page can still carry a stamp or a page number
SCANNED = 0.2  # share of pages without text that makes a book a scan


def _without_text(path: Path) -> list[int]:
    pymupdf.TOOLS.mupdf_display_errors(False)
    with pymupdf.open(path) as doc:
        blank = [i for i, page in enumerate(doc) if len(page.get_text().strip()) < ENOUGH_TEXT]
        return blank if len(blank) >= SCANNED * len(doc) else []


def _without_rules(picture: pymupdf.Pixmap) -> bytes:
    """The picture without its horizontal ruled lines, which tesseract reads as letters or lets hide the figures between them."""
    dark = bytes(255 if level < 200 else 0 for level in range(256))
    run = re.compile(rb"\xff{%d,}" % int(RULE * picture.xres))
    out = bytearray(picture.samples)
    shades = bytes(out).translate(dark)
    for row in range(picture.height):
        start = row * picture.stride
        for m in run.finditer(shades, start, start + picture.width):
            for near in range(-2, 3):  # its soft edges too
                if 0 <= row + near < picture.height:
                    a, b = m.start() + near * picture.stride, m.end() + near * picture.stride
                    out[a:b] = b"\xff" * (b - a)
    return b"P5 %d %d 255\n" % (picture.width, picture.height) + bytes(out)


def _read_page(job: tuple[Path, int], dpi: int = DPI, wipe_rules: bool = True) -> bytes:
    """One page as a PDF that holds only the text found in its picture, where it stands on the page."""
    upright = _recognize(job, dpi, wipe_rules)
    if _sense(upright) >= SENSE:
        return upright
    return max([upright, *(_recognize(job, dpi, wipe_rules, turn) for turn in (90, 270))], key=_sense)  # scanned sideways?


def _sense(page: bytes) -> float:
    """The share of the text on a page that looks like words and figures."""
    with pymupdf.open(stream=page, filetype="pdf") as doc:
        words = doc[0].get_text().split()
    return sum(bool(re.fullmatch(r"\W*([A-Za-z]{4,}|[\d,]*\d{2,}(\.\d\d)?)\W*", w)) for w in words) / max(len(words), 1)


def _recognize(job: tuple[Path, int], dpi: int, wipe_rules: bool, turn: int = 0) -> bytes:
    path, number = job
    pymupdf.TOOLS.mupdf_display_errors(False)
    with pymupdf.open(path) as doc:
        doc[number].set_rotation((doc[number].rotation + turn) % 360)
        picture = doc[number].get_pixmap(dpi=dpi, colorspace="gray")
        picture.set_dpi(dpi, dpi)
        image = _without_rules(picture) if wipe_rules else picture.tobytes("pgm")
    done = subprocess.run(["tesseract", "-", "-", "--psm", "6", "--dpi", str(dpi), "-c", "textonly_pdf=1", "pdf"],
                          input=image, capture_output=True, check=True, env={**os.environ, "OMP_THREAD_LIMIT": "1"}, timeout=300)
    return done.stdout


def _assemble(path: Path, pages: dict[int, bytes], out: Path) -> None:
    with pymupdf.open(path) as doc, pymupdf.open() as book:
        for number in range(len(doc)):
            if number in pages:
                with pymupdf.open(stream=io.BytesIO(pages[number]), filetype="pdf") as page:
                    book.insert_pdf(page)
            else:
                book.insert_pdf(doc, from_page=number, to_page=number)
        out.parent.mkdir(parents=True, exist_ok=True)
        book.set_metadata({"producer": PRODUCER})
        partial = out.with_suffix(".part")
        book.save(partial, garbage=3, deflate=True)
        partial.replace(out)


def looked_twice(copy: Path) -> bool:
    with pymupdf.open(copy) as doc:
        return doc.metadata.get("subject") == TWICE


def second_look(path: Path, copy: Path, bad_pages, check) -> None:
    """Reads the pages that did not add up again, in other ways, and keeps a new reading only where more of the book adds up.

    check takes the book as bytes and returns the checks that fail and the number of lines read. A reading that loses
    lines is refused, since a page that cannot be read also has nothing wrong with it.
    """
    best = copy.read_bytes()
    problems, lines = check(best)
    left = len(problems)
    for dpi, wipe_rules in SECOND:
        for number in sorted(bad_pages(best)):
            with pymupdf.open(stream=best, filetype="pdf") as doc, pymupdf.open(stream=_read_page((path, number - 1), dpi, wipe_rules), filetype="pdf") as page:
                doc.delete_page(number - 1)
                doc.insert_pdf(page, start_at=number - 1 if number <= len(doc) else -1)
                doc.set_metadata({"producer": PRODUCER})
                tried = doc.tobytes()
            problems, count = check(tried)
            if (len(problems), -count) < (left, -lines) and count >= lines:
                best, left, lines = tried, len(problems), count
            if not left:
                break
        if not left:
            break
    with pymupdf.open(stream=best, filetype="pdf") as doc:
        doc.set_metadata({"producer": PRODUCER, "subject": TWICE})
        partial = copy.with_suffix(".part")
        doc.save(partial, garbage=3, deflate=True)
    partial.replace(copy)


def is_scan(path: Path) -> bool:
    """Whether most pages are pictures."""
    blank = _without_text(path)
    with pymupdf.open(path) as doc:
        return len(blank) > len(doc) / 2


def readings(path: Path, folder: Path) -> list[Path]:
    """Copies of a scan with text, each read in another way, so that they can be compared. Made once and kept."""
    out = []
    for number, (dpi, wipe_rules) in enumerate(((DPI, True), *SECOND)):
        copy = folder / (f"{path.stem}.{dpi}{'' if wipe_rules else '-ruled'}.pdf" if number else path.name)
        out.append(copy)
        if copy.exists():
            continue
        if not shutil.which("tesseract"):
            raise SystemExit("Some budgets are scans. Install tesseract-ocr to read them.")
        blank = _without_text(path)
        with ProcessPoolExecutor() as pool:
            pages = pool.map(_read_page, [(path, n) for n in blank], [dpi] * len(blank), [wipe_rules] * len(blank))
            _assemble(path, dict(zip(blank, pages)), copy)
        print(f"read {len(blank)} scanned pages of {path.name}, reading {number + 1} of {1 + len(SECOND)}", flush=True)
    return out


def with_text(paths: list[Path], folder: Path) -> dict[Path, Path]:
    """For each scanned book, a copy with text, made once and kept in the folder. Other books are not listed."""
    out = {}
    with ProcessPoolExecutor() as pool:
        for path, blank in zip(paths, pool.map(_without_text, paths)):
            if not blank:
                continue
            copy = out[path] = folder / path.name  # the name holds a hash of the file, so a new scan is read again
            if copy.exists():
                continue
            if not shutil.which("tesseract"):
                raise SystemExit("Some budgets are scans. Install tesseract-ocr to read them.")
            pages = pool.map(_read_page, [(path, n) for n in blank])
            _assemble(path, dict(zip(blank, pages)), copy)
            print(f"read {len(blank)} scanned pages of {path.name}", flush=True)
    return out
