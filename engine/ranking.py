"""
Sector scoring and zones. Context for the plan, not a signal on its own.

  score_sectors   one comparable 0-100 number per sector (relative strength,
                  breadth, long-term trend, direction of the breadth oscillator)
  classify_zone   leading / building / neutral / avoid, with a one-line reason

A sector in the avoid zone blocks new buys in it. The others only nudge the
ranking of the buy and watch lists.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

# Sector score weights. Cross-sectional percentile ranks within one market,
# so a score of 80 means "stronger than 80% of this market's themes today",
# not an absolute claim.
SECTOR_WEIGHTS = {
    "rs_1m": 0.22,        # leading right now
    "rs_3m": 0.15,        # leading over the quarter, less noisy
    "breadth_50d": 0.20,  # is the move broad or carried by two names
    "trend_200d": 0.13,   # above a rising long-term average
    "osc_slope": 0.18,    # is the cycle improving -- the forward-looking part
    "osc_level": 0.12,    # where in its own range it sits
}


def oscillator_slope(osc: pd.Series, lookback: int = 20) -> float:
    """
    Change in the oscillator over the last `lookback` sessions.

    This is the single most important input for spotting a theme that is
    building. Level alone cannot distinguish a theme at 40 on the way up from
    one at 40 on the way down, and those are opposite situations.
    """
    s = osc.dropna()
    if len(s) < lookback + 1:
        return np.nan
    return float(s.iloc[-1] - s.iloc[-1 - lookback])


def score_sectors(themes: dict) -> pd.DataFrame:
    """
    themes: {name: {"oscillator": Series, "group": dict, "in_cycle": bool}}

    Returns a DataFrame indexed by theme, with the component percentiles, the
    composite score, and a rank.
    """
    rows = []
    for name, t in themes.items():
        g = t.get("group") or {}
        osc = t.get("oscillator")
        osc_now = float(osc.dropna().iloc[-1]) if osc is not None and len(osc.dropna()) else np.nan
        rows.append({
            "theme": name,
            "rs_1m": g.get("rs_1m"),
            "rs_3m": g.get("rs_3m"),
            "breadth_50d": g.get("pct_above_50d"),
            "trend_200d": (g.get("dist_200d") or 0) * (1.5 if g.get("rising_200d") else 0.5)
                          if g.get("dist_200d") is not None else np.nan,
            "osc_slope": oscillator_slope(osc) if osc is not None else np.nan,
            "osc_level": osc_now,
            "oscillator": osc_now,
            "in_cycle": bool(t.get("in_cycle")),
            "members": g.get("members"),
            "ret_1m": g.get("ret_1m"),
            "ret_3m": g.get("ret_3m"),
            "dist_50d": g.get("dist_50d"),
            "rising_50d": g.get("rising_50d"),
            "dist_200d": g.get("dist_200d"),
            "rising_200d": g.get("rising_200d"),
        })

    df = pd.DataFrame(rows).set_index("theme")
    if df.empty:
        return df

    score = pd.Series(0.0, index=df.index)
    used = 0.0
    for col, w in SECTOR_WEIGHTS.items():
        v = df[col]
        if v.notna().sum() < 2:
            continue
        # pct=True gives 0..1; fill missing at the median so one absent
        # component does not push a theme to the bottom.
        score += v.rank(pct=True).fillna(0.5) * w
        used += w
    df["score"] = (score / used * 100).round(1) if used else np.nan
    df = df.sort_values("score", ascending=False)
    df.insert(0, "rank", range(1, len(df) + 1))
    return df


def classify_zone(row: pd.Series) -> tuple[str, str]:
    """
    Sort a theme into a zone and give the one-line reason.

    The governing rule: **'building' must mean improving.** Every path into that
    zone requires a rising oscillator. A high rank with a collapsing oscillator
    is a sector that has already had its run, not one about to have it, and
    painting it amber would invite exactly the wrong trade.

    'leading' likewise needs confirmation from breadth and trend, not just a
    good month. Rank alone is relative -- in a weak market something ranks
    first regardless.

    Returns (zone, reason).
    """
    score = row.get("score", np.nan)
    slope = row.get("osc_slope", np.nan)
    breadth = row.get("breadth_50d", np.nan)
    rising50 = bool(row.get("rising_50d", False))
    rising200 = bool(row.get("rising_200d", False))
    d200 = row.get("dist_200d", np.nan)
    in_cycle = bool(row.get("in_cycle", False))

    has_slope = pd.notna(slope)
    rising_osc = has_slope and slope > 0
    # A strong surge is the signature of a cycle trough, and at a trough breadth
    # is low by definition. So a surge lifts the low-breadth veto below --
    # otherwise the 'avoid' rules would hide exactly the entries this system
    # exists to find. The reason text still flags the thin breadth.
    surging = has_slope and slope >= 8

    # ---- Leading: acted on, or top-ranked with breadth and trend agreeing.
    if in_cycle:
        return "leading", "Cycle entry triggered; basket held"
    if pd.notna(score) and score >= 68 and rising50 and pd.notna(breadth) and breadth >= 50:
        return "leading", (f"Top-ranked, {breadth:.0f}% of members above their 50-day, "
                           f"trend rising")

    # ---- Avoid: weak and still deteriorating. Checked before 'building' so a
    # broken sector cannot be rescued by a small bounce in its oscillator.
    if pd.notna(score) and score <= 30 and (not has_slope or slope <= 0):
        return "avoid", "Bottom-ranked and the cycle is still falling"
    if pd.notna(breadth) and breadth <= 25 and not rising200 and not surging:
        return "avoid", (f"Only {breadth:.0f}% of members above their 50-day, "
                         f"long-term trend falling")
    if pd.notna(d200) and d200 < -0.10 and not rising200 and not rising_osc:
        return "avoid", "Well below a falling 200-day, no sign of a turn"

    # ---- Building: the oscillator must be climbing. No exceptions.
    if rising_osc:
        if slope >= 8 and pd.notna(breadth) and breadth >= 35:
            return "building", (f"Oscillator up {slope:.0f} points in a month, "
                                f"breadth recovering to {breadth:.0f}%")
        if slope >= 8:
            return "building", (f"Oscillator up {slope:.0f} points in a month, "
                                f"but breadth still thin")
        if pd.notna(score) and score >= 50 and rising50:
            return "building", (f"Mid-ranked with the cycle turning up "
                                f"(+{slope:.0f} in a month)")

    # ---- Everything else, with a reason that says which piece is missing.
    if pd.notna(score) and score >= 68:
        if has_slope and slope <= 0:
            return "neutral", (f"Ranks high but the cycle is rolling over "
                               f"({slope:+.0f} in a month) -- late, not early")
        return "neutral", "Ranks high but breadth or trend has not confirmed"
    if pd.notna(score) and score <= 35:
        return "neutral", "Weak, though not deteriorating fast enough to write off"
    return "neutral", "Neither improving nor deteriorating enough to act on"
