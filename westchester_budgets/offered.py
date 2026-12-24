"""Which school years the state's own pages offer for each source, including years this project has not loaded."""
from __future__ import annotations

import html
import re
from urllib.parse import urljoin

import polars as pl

from . import st3
from .fetch import Fetcher

COMPTROLLER = "https://wwe1.osc.state.ny.us/localgov/findata/financial-data-for-local-governments.cfm"
REPORT_CARDS = "https://www.p12.nysed.gov/mgtserv/propertytax/"
LINK = re.compile(r'<a\s[^>]*?href="([^"]+)"([^>]*)>(.*?)</a>', re.S | re.I)


def comptroller_years(page: str) -> dict[int, str]:
    """The years of the form that gives the totals by category."""
    form = page.partition('id="years-container"')[2].partition("</form>")[0]
    return {int(year): COMPTROLLER for year in re.findall(r'<label for="(\d{4})"', form)}


def account_years(page: str) -> dict[int, str]:
    """The ST-3 reports, named for the June they end in."""
    return {int(m[1]): urljoin(st3.PAGE, href.replace(" ", "%20")) for href, attributes, _ in LINK.findall(page)
            if (m := re.search(r"ST-3 data ending June, (\d{4})", attributes))}


def report_card_years(page: str) -> dict[int, str]:
    """The property tax report cards every district files before its May budget vote, without re-votes and reserves."""
    out = {}
    for href, _, text in LINK.findall(page):
        text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())
        if m := re.fullmatch(r"(20\d\d)-(\d\d)(?: Property Tax Report Card Data)?", text):
            out.setdefault(int(m[1]) + 1, urljoin(REPORT_CARDS, href.replace(" ", "%20")))
    return out


SOURCES = {"comptroller": (COMPTROLLER, comptroller_years), "accounts": (st3.PAGE, account_years),
           "report cards": (REPORT_CARDS, report_card_years)}


def fetch(fetcher: Fetcher) -> pl.DataFrame:
    rows = []
    for source, (url, read) in SOURCES.items():
        path, _ = fetcher.get(f"offered/{source.replace(' ', '-')}.html", url)
        years = read(path.read_text(errors="replace"))
        if len(years) < 10:
            raise ValueError(f"{source}: only {len(years)} years found on {url}")
        rows += [{"source": source, "year": year, "url": link} for year, link in years.items()]
    return pl.DataFrame(rows).sort("source", "year")
