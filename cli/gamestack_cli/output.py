import os
import shutil
import sys
import textwrap
import unicodedata

MIN_COLUMN = 6
GAP = "  "
UNLIMITED_WIDTH = 10_000
BOLD = "1"
DIM = "2"


def clean(value, keep_newlines: bool = False):
    if isinstance(value, dict):
        return {key: clean(item, key in ("notes", "summary")) for key, item in value.items()}
    if isinstance(value, list):
        return [clean(item) for item in value]
    if not isinstance(value, str):
        return value
    allowed = "\n" if keep_newlines else ""
    spaced = value.replace("\t", " ") if keep_newlines else " ".join(value.split())
    return "".join(c for c in spaced if c in allowed or not unicodedata.category(c).startswith("C"))


def terminal_width() -> int:
    if sys.stdout.isatty() or os.environ.get("COLUMNS"):
        return shutil.get_terminal_size().columns
    return UNLIMITED_WIDTH


def style(text: str, code: str) -> str:
    if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
        return text
    return f"\x1b[{code}m{text}\x1b[0m"


def _char_width(char: str) -> int:
    if unicodedata.combining(char):
        return 0
    return 2 if unicodedata.east_asian_width(char) in "WF" else 1


def display_width(text: str) -> int:
    return sum(map(_char_width, text))


def fit(text: str, width: int) -> str:
    if display_width(text) <= width:
        return text
    kept = ""
    for char in text:
        if display_width(kept + char) >= width:
            break
        kept += char
    return kept.rstrip() + "…"


def _column_widths(rows: list[list[str]], available: int) -> list[int]:
    widths = [max(display_width(row[i]) for row in rows) for i in range(len(rows[0]))]
    while sum(widths) > available:
        widest = widths.index(max(widths))
        if widths[widest] <= MIN_COLUMN:
            break
        widths[widest] -= 1
    return widths


def table(headers: list[str], rows: list[list[str]]) -> None:
    everything = [headers, *rows]
    widths = _column_widths(everything, terminal_width() - len(GAP) * (len(headers) - 1))
    for index, row in enumerate(everything):
        cells = [fit(cell, width) for cell, width in zip(row, widths)]
        line = GAP.join(cell + " " * (width - display_width(cell)) for cell, width in zip(cells, widths)).rstrip()
        print(style(line, BOLD) if index == 0 else line)


def fields(pairs: list[tuple[str, object]]) -> None:
    shown = [(label, str(value)) for label, value in pairs if value not in (None, "", [])]
    if not shown:
        return
    indent = max(len(label) for label, _ in shown) + len(GAP)
    for label, value in shown:
        lines = textwrap.wrap(value, max(terminal_width() - indent, 20)) or [""]
        print(style(label.ljust(indent), DIM) + lines[0])
        for line in lines[1:]:
            print(" " * indent + line)


def heading(text: str) -> None:
    print(style(fit(text, terminal_width()), BOLD))


def paragraph(text: str) -> None:
    for line in text.splitlines():
        print(textwrap.fill(line, terminal_width()))
