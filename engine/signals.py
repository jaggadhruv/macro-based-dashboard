"""
Sector-level state: equal-weight returns, share of members above their 50- and
200-day averages, and strength against the market index.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def true_range(high: pd.DataFrame, low: pd.DataFrame, close: pd.DataFrame) -> pd.DataFrame:
    """Standard true range: the widest of today's span, or either gap from
    yesterday's close. Gaps matter -- a name that opens 5% up and closes flat
    has moved 5%, which a high-minus-low measure would miss."""
    prev = close.shift(1)
    return pd.concat([
        (high - low).stack(future_stack=True),
        (high - prev).abs().stack(future_stack=True),
        (low - prev).abs().stack(future_stack=True),
    ], axis=1).max(axis=1).unstack()


def atr(high, low, close, window: int = 14) -> pd.DataFrame:
    return true_range(high, low, close).rolling(window, min_periods=window).mean()


def group_state(
    close: pd.DataFrame,
    members: list[str],
    as_of: pd.Timestamp | None = None,
    benchmark: pd.Series | None = None,
) -> dict:
    """
    Theme-level summary. Equal-weight the members rather than
    capitalisation-weight: we want the health of the group, not of its two
    largest names.
    """
    as_of = as_of or close.index[-1]
    cols = [m for m in members if m in close.columns]
    c = close.loc[:as_of, cols].dropna(how="all")
    if c.shape[1] < 3:
        return {}

    norm = c / c.iloc[0]
    idx = norm.mean(axis=1)          # equal-weight group index

    ma50 = c.rolling(50).mean()
    ma200 = c.rolling(200).mean()
    above50 = float((c.iloc[-1] > ma50.iloc[-1]).mean() * 100)
    above200 = float((c.iloc[-1] > ma200.iloc[-1]).mean() * 100)

    res = {
        "members": c.shape[1],
        "pct_above_50d": round(above50, 1),
        "pct_above_200d": round(above200, 1),
    }
    for label, n in (("1w", 5), ("1m", 21), ("3m", 63), ("6m", 126)):
        if len(idx) > n:
            res[f"ret_{label}"] = round(float(idx.iloc[-1] / idx.iloc[-1 - n] - 1.0), 4)

    if benchmark is not None:
        b = benchmark.loc[:as_of]
        # Store the benchmark's own returns too: relative strength over more
        # than one horizon needs them, and recomputing per theme would be waste.
        for label, n in (("1m", 21), ("3m", 63)):
            if len(b) > n:
                res[f"bench_{label}"] = round(float(b.iloc[-1] / b.iloc[-1 - n] - 1.0), 4)
        if "bench_1m" in res and "ret_1m" in res:
            res["rs_1m"] = round(res["ret_1m"] - res["bench_1m"], 4)
        if "bench_3m" in res and "ret_3m" in res:
            res["rs_3m"] = round(res["ret_3m"] - res["bench_3m"], 4)

    for w in (20, 50, 200):
        if len(idx) > w + 10:
            ma = idx.rolling(w).mean()
            res[f"dist_{w}d"] = round(float(idx.iloc[-1] / ma.iloc[-1] - 1.0), 4)
            lag = max(3, w // 4)
            res[f"rising_{w}d"] = bool(ma.iloc[-1] > ma.iloc[-1 - lag])

    return res
