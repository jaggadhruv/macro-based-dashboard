"""
Price clean-up, done once right after loading, before anything is measured.

Every indicator in this tool is a rolling calculation over a table of prices
(200-day averages, breadth, returns). A single missing day inside a window
blanks the result for that stock for the whole window, and a date that only the
index traded (a special session) blanks it for every stock. Free data has both.
So, before any calculation:

  1. drop dates that almost no stock in the universe traded (index-only rows);
  2. carry each stock's last price through a gap of up to GAP_FILL sessions.

A stock that has really stopped trading is not papered over: after GAP_FILL
sessions its prices are missing again and the coverage report flags it.
"""

from __future__ import annotations

import pandas as pd

GAP_FILL = 5          # sessions a missing price is carried forward
MIN_COVERAGE = 0.2    # a date needs prices for at least 20% of the usual count


def clean_calendar(ohlcv: dict, tickers: list[str], min_cov: float = MIN_COVERAGE):
    """Drop dates on which almost none of `tickers` has a close.
    Returns (cleaned ohlcv, list of dropped dates)."""
    close = ohlcv["Close"]
    cols = [t for t in tickers if t in close.columns]
    if not cols:
        return ohlcv, []
    n = close[cols].notna().sum(axis=1)
    # Measured against the busiest day in the surrounding month, so stocks
    # listed later do not make early dates look empty.
    typical = n.rolling(21, min_periods=1, center=True).max()
    keep = n >= min_cov * typical
    dropped = list(close.index[~keep])
    if not dropped:
        return ohlcv, []
    return {k: v.loc[keep.reindex(v.index, fill_value=False)] for k, v in ohlcv.items()}, dropped


def fill_gaps(ohlcv: dict, limit: int = GAP_FILL) -> dict:
    """Carry prices through short gaps so rolling windows stay intact."""
    out = {}
    for k, v in ohlcv.items():
        out[k] = v.ffill(limit=limit) if k in ("Close", "Open", "High", "Low") else v
    return out


def latest_day_note(close: pd.DataFrame, tickers: list[str]) -> str | None:
    """A message when the newest date is only partly filled by the source."""
    cols = [t for t in tickers if t in close.columns]
    if not cols or len(close) < 2:
        return None
    have = int(close[cols].iloc[-1].notna().sum())
    usual = int(close[cols].iloc[-21:].notna().sum(axis=1).max())
    if usual and have < 0.8 * usual:
        return (f"The latest day ({close.index[-1].date()}) has prices for only {have} of "
                f"{usual} companies so far; the others use their previous close.")
    return None
