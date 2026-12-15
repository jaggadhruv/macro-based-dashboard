"""
Turning the sector scores into decisions.

Four answers, in the order the page shows them:

  rising_now    The 3 sectors with the strongest momentum right now. Useful to
                know, but strength that is already visible is often late.

  buy_range     Sectors where the timing is good: a BUY triggered recently, the
                cycle is about to trigger, or the sector is turning up from a low
                level. Each must still have room to run: a sector whose
                oscillator is near its top (it has already run) is left out.

  bets          The top 3 sectors from the buying range that have quality stocks
                to buy, each with its top 5 stocks.

  industries    A finer view: Yahoo's industry groups ranked by strength. No cycle
                signals here (most industries are too small for the oscillator).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

ROOM_TOP = 75.0        # the oscillator's exit zone: at or above this, the move is late
BUILD_SLOPE = 5.0      # oscillator points gained in a month to count as turning up
BUILD_MAX = 60.0       # a "turning up" sector must start from below this level


def _f(v):
    try:
        x = float(v)
        return None if np.isnan(x) else x
    except (TypeError, ValueError):
        return None


def stage(osc) -> str:
    """Where a sector is in its own range: Early, Mid, Late or Extended."""
    o = _f(osc)
    if o is None:
        return "—"
    if o < 35:
        return "Early"
    if o < 60:
        return "Mid"
    if o < ROOM_TOP:
        return "Late"
    return "Extended"


def _pct_rank(values: dict) -> dict:
    s = pd.Series({k: v for k, v in values.items() if v is not None}, dtype=float)
    if s.empty:
        return {}
    return s.rank(pct=True).to_dict()


def buy_range(sectors: list[dict], fresh_weeks: int = 8) -> list[dict]:
    """
    Sectors in the buying range, best timing first. Score out of 100:
      timing  up to 40  BUY: 40 minus 2.5 per week since the trigger; GET READY: 30;
                        turning up: 15 plus half the monthly oscillator gain (max 25)
      room    up to 30  how far the oscillator is below its top zone (75)
      improve up to 30  oscillator gain and 1-month relative strength, ranked
                        against the other sectors
    """
    slope_rank = _pct_rank({s["theme"]: _f(s.get("osc_slope")) for s in sectors})
    rs_rank = _pct_rank({s["theme"]: _f(s.get("rs_1m")) for s in sectors})
    out = []
    for s in sectors:
        osc, slope = _f(s.get("oscillator")), _f(s.get("osc_slope"))
        st = s.get("status")
        if why_not(s) is not None:
            continue
        weeks = _f(s.get("weeks_since_buy"))
        if st == "BUY":
            timing, why = max(20.0, 40.0 - 2.5 * (weeks or 0)), f"BUY triggered {weeks:.0f} weeks ago"
        elif st == "GET READY":
            timing, why = 30.0, "cycle about to trigger (oscillator in the buy zone)"
        elif slope is not None and slope >= BUILD_SLOPE and osc is not None and osc <= BUILD_MAX:
            timing, why = min(25.0, 15.0 + slope / 2), f"turning up (+{slope:.0f} in a month)"
        else:
            continue
        room = 30.0 * max(0.0, 1.0 - (osc or 0) / ROOM_TOP)
        improve = 15.0 * slope_rank.get(s["theme"], 0.5) + 15.0 * rs_rank.get(s["theme"], 0.5)
        score = round(timing + room + improve, 1)
        bits = [why, f"oscillator {osc:.0f} of 100 ({stage(osc).lower()}, room to {ROOM_TOP:.0f})"
                if osc is not None else None]
        if slope is not None and not why.startswith("turning up"):
            bits.append(f"{'+' if slope >= 0 else ''}{slope:.0f} in a month")
        rs = _f(s.get("rs_1m"))
        if rs is not None:
            bits.append(f"{rs * 100:+.1f}% vs the index this month")
        out.append({"theme": s["theme"], "score": score, "status": st, "stage": stage(osc),
                    "oscillator": osc, "osc_slope": slope, "rs_1m": rs, "rs_3m": _f(s.get("rs_3m")),
                    "breadth_50d": _f(s.get("breadth_50d")), "weeks_since_buy": weeks,
                    "timing": round(timing, 1), "room": round(room, 1), "improve": round(improve, 1),
                    "why": " · ".join(b for b in bits if b),
                    "n_picks": len(s.get("picks") or [])})
    out.sort(key=lambda r: -r["score"])
    for i, r in enumerate(out, 1):
        r["range_rank"] = i
    return out


def why_not(s: dict) -> str | None:
    """Why a sector is NOT in the buying range (None if it may be)."""
    osc, slope = _f(s.get("oscillator")), _f(s.get("osc_slope"))
    st = s.get("status")
    if st == "EXIT":
        return "its cycle has just ended"
    if st == "AVOID" or s.get("zone") == "avoid":
        return "weak and still deteriorating"
    if osc is not None and osc >= ROOM_TOP:
        return f"already run: oscillator {osc:.0f} of 100"
    if st == "HOLD":
        w = _f(s.get("weeks_since_buy"))
        return (f"cycle running {w:.0f} weeks: past the buying window" if w is not None
                else "cycle running: past the buying window")
    if st in ("BUY", "GET READY"):
        return None
    if slope is None or slope < BUILD_SLOPE:
        return ("not turning up yet" + (f" ({slope:+.0f} in a month)" if slope is not None else ""))
    if osc is not None and osc > BUILD_MAX:
        return f"rising, but from a high level (oscillator {osc:.0f})"
    return None


def rising_now(sectors: list[dict], n: int = 3) -> list[dict]:
    """The strongest sectors right now: positive relative strength and a rising
    oscillator first, ranked by the sector score; topped up by score if needed."""
    up = [s for s in sectors if (_f(s.get("rs_1m")) or 0) > 0 and (_f(s.get("osc_slope")) or 0) > 0]
    rest = [s for s in sectors if s not in up]
    chosen = sorted(up, key=lambda s: -(_f(s.get("score")) or 0))[:n]
    if len(chosen) < n:
        chosen += sorted(rest, key=lambda s: -(_f(s.get("score")) or 0))[: n - len(chosen)]
    out = []
    for s in chosen:
        osc = _f(s.get("oscillator"))
        late = osc is not None and osc >= 60
        out.append({k: s.get(k) for k in ("theme", "score", "rank", "zone", "status", "oscillator",
                                          "osc_slope", "rs_1m", "rs_3m", "ret_1m", "ret_3m",
                                          "breadth_50d", "weeks_since_buy", "last_buy")}
                   | {"stage": stage(osc),
                      "note": ("Much of the move may already be done: the oscillator is "
                               f"{osc:.0f} of 100." if late else
                               "Still early to mid in its range.")})
    return out


def bets(ranges: list[dict], sectors_by_name: dict, n: int = 3, per: int = 5) -> list[dict]:
    """The top `n` sectors from the buying range that have stocks to buy."""
    out = []
    for r in ranges:
        sec = sectors_by_name.get(r["theme"]) or {}
        picks = sec.get("bet_stocks") if sec.get("bet_stocks") is not None else (sec.get("picks") or [])
        if not picks:
            continue
        out.append({**r, "stocks": picks[:per]})
        if len(out) >= n:
            break
    return out


def industries(frames: dict[str, pd.DataFrame], bench_3m: float | None,
               min_names: int = 4) -> list[dict]:
    """Yahoo industry groups ranked by strength: 1-month relative strength 40%,
    3-month return 30%, share of members above their 50-day 30%."""
    rows = [f for f in frames.values() if f is not None and not f.empty and "industry" in f.columns]
    if not rows:
        return []
    allm = pd.concat(rows)
    allm = allm[~allm.index.duplicated(keep="first")]
    allm = allm[allm["industry"].notna() & (allm["industry"].astype(str) != "")]
    if allm.empty:
        return []
    theme_of = {}
    for th, f in frames.items():
        if f is not None:
            for tk in f.index:
                theme_of.setdefault(tk, th)
    out = []
    for ind, g in allm.groupby("industry"):
        if len(g) < min_names:
            continue
        r3 = _f(pd.to_numeric(g.get("ret_3m"), errors="coerce").mean())
        top = g.sort_values("rs_1m", ascending=False).head(3).index.tolist() if "rs_1m" in g else []
        qp = g.get("quality_passed")
        out.append({
            "industry": ind, "names": int(len(g)),
            "themes": sorted({theme_of.get(t) for t in g.index if theme_of.get(t)}),
            "rs_1m": _f(pd.to_numeric(g.get("rs_1m"), errors="coerce").mean()),
            "ret_1m": _f(pd.to_numeric(g.get("ret_1m"), errors="coerce").mean()),
            "ret_3m": r3,
            "rs_3m": (r3 - bench_3m) if (r3 is not None and bench_3m is not None) else None,
            "breadth_50d": round(float((pd.to_numeric(g.get("dist_50d"), errors="coerce") > 0).mean() * 100), 1),
            "quality": int(qp.fillna(False).astype(bool).sum()) if qp is not None else None,
            "leaders": top,
        })
    if not out:
        return []
    df = pd.DataFrame(out).set_index("industry")
    score = pd.Series(0.0, index=df.index)
    used = 0.0
    for col, w in (("rs_1m", 0.4), ("ret_3m", 0.3), ("breadth_50d", 0.3)):
        if df[col].notna().sum() >= 2:
            score += df[col].rank(pct=True).fillna(0.5) * w
            used += w
    df["score"] = (score / used * 100).round(1) if used else None
    df = df.sort_values("score", ascending=False)
    df["rank"] = range(1, len(df) + 1)
    df["rising"] = (df["rs_1m"].fillna(0) > 0) & (df["breadth_50d"] >= 50)
    return [{"industry": i, **r} for i, r in df.reset_index(drop=False).set_index("industry").to_dict("index").items()]
