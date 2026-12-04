"""
The universe: which companies the tool looks at.

Maintained as two plain lists, one ticker per line:

    universe/india.csv   NSE symbols, as in the Nifty 500 list (RELIANCE, M&M)
    universe/us.csv      US symbols, as in the S&P 500 list (AAPL, BRK.B)

To refresh, replace a file's lines with the tickers from the latest index
list (Nifty 500 from niftyindices.com; S&P 500 constituents). Keep the
"ticker" header. Blank lines and lines starting with # are ignored, so you
can leave notes.

Sectors are not kept here. Each company's sector comes from Yahoo with its
financial statements, so both markets use the same 11 standard sectors.
"""

from __future__ import annotations

import csv
from pathlib import Path

FOLDER = Path(__file__).resolve().parent / "universe"
FILES = {"india": FOLDER / "india.csv", "us": FOLDER / "us.csv"}


def symbols(market: str) -> list[str]:
    """The tickers exactly as written in the file."""
    path = FILES[market]
    out, seen = [], set()
    with open(path, newline="", encoding="utf-8-sig") as f:
        for i, row in enumerate(csv.reader(f)):
            if not row:
                continue
            t = row[0].strip()
            if not t or t.startswith("#") or (i == 0 and t.lower() == "ticker"):
                continue
            if t not in seen:
                seen.add(t)
                out.append(t)
    return out


def to_yahoo(market: str, symbol: str) -> str:
    """NSE symbol -> SYMBOL.NS; US class shares BRK.B -> BRK-B (Yahoo's form)."""
    s = symbol.strip().upper()
    if market == "india":
        return s if s.endswith(".NS") or s.endswith(".BO") else f"{s}.NS"
    return s.replace(".", "-")


def tickers(market: str) -> list[str]:
    """Yahoo symbols for the market's universe, in file order."""
    return [to_yahoo(market, s) for s in symbols(market)]


UNCLASSIFIED = "Unclassified"


def sector_map(tickers_: list[str], records: dict) -> dict[str, str]:
    """Sector of each ticker, from its statements record (Yahoo's sector).
    Companies with no record yet are 'Unclassified' until their first
    successful statements download."""
    out = {}
    for t in tickers_:
        sec = ((records.get(t) or {}).get("sector") or "").strip()
        out[t] = sec or UNCLASSIFIED
    return out
