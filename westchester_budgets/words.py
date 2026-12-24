"""How amounts, changes and lists are written, on every page."""
from __future__ import annotations


def money(value: float, sign: bool = False) -> str:
    """Rounded for reading: $359.5 million, $82,895."""
    mark = "-" if value < 0 else "+" if sign and value > 0 else ""
    value = abs(value)
    if value >= 999_950:
        return f"{mark}${value / 1e6:,.1f} million"
    return f"{mark}${value:,.0f}"


def short(value: float, sign: bool = False) -> str:
    """For table cells: $359.5M."""
    return money(value, sign).replace(" million", "M")


def percent(new: float, old: float, year: str) -> str:
    """A change in percent, or the starting amount where a percent would say little. Written the same way in site.js."""
    if not old:
        return f"none in {year}"
    if old < 0 or new / old > 4:
        return f"from {short(old)}"
    return f"{(new / old - 1) * 100:+.1f}%"


def moved(new: float, old: float) -> str:
    """'up $12.0 million (3.4%)', for use in a sentence."""
    if new == old:
        return "unchanged"
    return f"{'up' if new > old else 'down'} {money(abs(new - old))} ({abs(new / old - 1) * 100:.1f}%)"


def listing(names: list[str], word: str) -> str:
    """'A, B or C'."""
    return f" {word} ".join(filter(None, (", ".join(names[:-1]), *names[-1:])))
