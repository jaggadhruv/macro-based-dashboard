"""
Entry gate.

The financial gate decides WHAT may be bought. This decides WHEN.

A company in the pool is only a buy when its price is in a sensible place:

  pullback   long-term trend intact, price has come back close to its rising
             50-day average (between 3% below and 6% above it)
  breakout   price has just cleared its previous three-month high, within the
             last two weeks, and is still within 5% of that level

and in both cases it is not stretched (under 2.5 daily ranges above its 20-day
average).

Anything else in the pool is on the WATCH list, with the reason and the price
level that would turn it into a buy. That level is the actionable part: it can
be set as a price alert.

Every buy comes with a stop. For a 6-12 month hold the stop has to be wide
enough to survive normal swings, so the risk is kept between 7% and 15% of the
entry price, placed under the recent low and the 50-day average.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from engine.quality import trend_health

CFG = dict(
    pullback_lo=-0.03, pullback_hi=0.06,   # distance from the 50-day average
    max_ext=2.5,                           # daily ranges above the 20-day
    pivot_days=60, pivot_recent=10, breakout_room=0.05,
    min_risk=0.07, max_risk=0.15,
)


def entry_check(close: pd.Series, high: pd.Series | None = None,
                low: pd.Series | None = None, volume: pd.Series | None = None) -> dict:
    """
    Returns a dict with `state`:
      "buy"        entry gate passes today
      "watch"      trend is healthy, price is not in a buy zone yet
      "not_ready"  the stock is falling or has too little history
    plus price levels used by the book and the page.
    """
    s = close.dropna()
    if len(s) < 260:
        return {"state": "not_ready", "why": "under a year of price history"}

    px = float(s.iloc[-1])
    ma20 = float(s.rolling(20).mean().iloc[-1])
    ma50s = s.rolling(50).mean()
    ma50, ma50_prev = float(ma50s.iloc[-1]), float(ma50s.iloc[-13])
    ma200 = float(s.rolling(200).mean().iloc[-1])

    if high is not None and low is not None:
        h, l = high.reindex(s.index), low.reindex(s.index)
        prev = s.shift(1)
        tr = pd.concat([h - l, (h - prev).abs(), (l - prev).abs()], axis=1).max(axis=1)
        atr = float(tr.rolling(14).mean().iloc[-1])
        low40 = float(l.iloc[-40:].min())
    else:
        atr = float(s.diff().abs().rolling(14).mean().iloc[-1])
        low40 = float(s.iloc[-40:].min())
    if not np.isfinite(atr) or atr <= 0:
        atr = px * 0.02

    out = {
        "price": round(px, 2), "ma50": round(ma50, 2), "ma200": round(ma200, 2),
        "ext": round((px - ma20) / atr, 2), "dist_50d": round(px / ma50 - 1.0, 4),
        "ret_6m": round(px / float(s.iloc[-127]) - 1.0, 4),
    }

    th = trend_health(s)
    out["from_high"] = th.get("drawdown_from_high")
    if not th["ok"]:
        out.update(state="not_ready", why="; ".join(th["reasons"][:2]))
        return out

    c = CFG
    rising50 = ma50 > ma50_prev
    zone_top = ma50 * (1 + c["pullback_hi"])
    out["zone_top"] = round(zone_top, 2)

    # previous three-month high, measured up to two weeks ago
    pivot = float(s.iloc[-(c["pivot_days"] + c["pivot_recent"]):-c["pivot_recent"]].max())
    was_below = float(s.iloc[-(c["pivot_recent"] + 1)]) <= pivot
    out["pivot"] = round(pivot, 2)

    vol_ok = True
    if volume is not None:
        v = volume.reindex(s.index).dropna()
        if len(v) > 60 and v.iloc[-60:-10].mean() > 0:
            vol_ok = float(v.iloc[-10:].max() / v.iloc[-60:-10].mean()) >= 1.3

    stretched = out["ext"] >= c["max_ext"]
    setup = None
    if (not stretched and was_below and pivot < px <= pivot * (1 + c["breakout_room"])
            and vol_ok):
        setup = "breakout"
        why = "cleared its previous three-month high in the last two weeks"
        buy_max = max(pivot * (1 + c["breakout_room"]), px * 1.02)
    elif (not stretched and rising50 and px > ma200
          and c["pullback_lo"] <= out["dist_50d"] <= c["pullback_hi"]
          and px / float(s.iloc[-6]) - 1.0 > -0.05):
        setup = "pullback"
        why = "long-term uptrend, price back near its rising 50-day average"
        buy_max = max(zone_top, px * 1.03)

    if setup:
        base = min(low40, ma50 - 1.5 * atr)
        risk = float(np.clip(1.0 - base / px, c["min_risk"], c["max_risk"]))
        out.update(state="buy", setup=setup, why=why,
                   stop=round(px * (1 - risk), 2), risk_pct=round(risk, 4),
                   buy_max=round(buy_max, 2))
        return out

    # healthy trend, but not a buy today: say why and what would change it
    if stretched or out["dist_50d"] > c["pullback_hi"]:
        how = "stretched above its averages" if stretched else "too far above its 50-day average"
        out.update(state="watch", why=how,
                   wait_for=f"a pullback to {zone_top:,.2f} or lower", alert=round(zone_top, 2),
                   alert_dir="below")
    elif out["dist_50d"] < c["pullback_lo"] or not rising50:
        out.update(state="watch", why="below its 50-day average, or that average is flat",
                   wait_for=f"a close back above {ma50:,.2f} with the average rising",
                   alert=round(ma50, 2), alert_dir="above")
    else:
        out.update(state="watch", why="in range but dropping fast this week",
                   wait_for="the fall to stop", alert=round(ma50, 2), alert_dir="above")
    return out
