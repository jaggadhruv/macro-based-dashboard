"""
Cycle engine.

Reverse-engineered from a working macro-momentum basket system, then made
reproducible: every number here comes from a published formula over price data.

Core idea:
  1. For a themed sub-universe, measure internal breadth (% of members above
     their long moving average).
  2. Percentile-rank that breadth over a trailing window -> 0-100 oscillator.
  3. Oscillator troughs (turns up out of the low zone) = NEW CYCLE, buy a basket.
  4. Oscillator peaks (turns down out of the high zone) = TAKE PROFITS, exit
     the whole basket together.

No look-ahead: every value at date t uses only data up to and including t.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


# ----------------------------------------------------------------------------
# 1. The oscillator
# ----------------------------------------------------------------------------

def breadth_oscillator(
    prices: pd.DataFrame,
    ma_window: int = 200,
    smooth: int = 10,
    percentile_window: int = 750,
    min_members: int = 10,
) -> pd.Series:
    """
    prices : DataFrame, index=DatetimeIndex, columns=tickers, values=close.
    Returns a 0-100 Series. 0 = breadth at its lowest in the trailing window.

    percentile_window of 750 trading days is roughly 3 years. Longer windows
    make the oscillator slower and the extremes rarer.
    """
    ma = prices.rolling(ma_window, min_periods=ma_window).mean()

    valid = prices.notna() & ma.notna()
    above = (prices > ma) & valid

    member_count = valid.sum(axis=1)
    raw = above.sum(axis=1) / member_count.replace(0, np.nan) * 100.0
    raw = raw.where(member_count >= min_members)

    smoothed = raw.rolling(smooth, min_periods=smooth).mean()

    # Percentile rank of the latest value within the trailing window.
    osc = smoothed.rolling(percentile_window, min_periods=250).apply(
        lambda w: (w <= w[-1]).mean() * 100.0, raw=True
    )
    return osc.rename("oscillator")


# ----------------------------------------------------------------------------
# 2. Cycle detection
# ----------------------------------------------------------------------------

def cycle_signals(
    osc: pd.Series,
    entry_zone: float = 25.0,
    exit_zone: float = 75.0,
    confirm_days: int = 3,
) -> pd.DataFrame:
    """
    ENTRY fires when the oscillator has been in the low zone and then closes
    above it for `confirm_days` consecutive days -- i.e. the trough has turned.
    EXIT fires symmetrically out of the high zone.

    Waiting for the turn rather than buying the first touch of the low zone is
    deliberate: a falling oscillator can sit under 25 for months.
    """
    osc = osc.dropna()
    if osc.empty:
        return pd.DataFrame(columns=["date", "signal", "oscillator"])

    rows = []
    state = "flat"          # flat | armed | long | primed
    run = 0

    for date, v in osc.items():
        if state == "flat":
            if v <= entry_zone:
                state, run = "armed", 0
        elif state == "armed":
            run = run + 1 if v > entry_zone else 0
            if run >= confirm_days:
                rows.append({"date": date, "signal": "ENTRY", "oscillator": v})
                state, run = "long", 0
        elif state == "long":
            if v >= exit_zone:
                state, run = "primed", 0
        elif state == "primed":
            run = run + 1 if v < exit_zone else 0
            if run >= confirm_days:
                rows.append({"date": date, "signal": "EXIT", "oscillator": v})
                state, run = "flat", 0

    return pd.DataFrame(rows)
