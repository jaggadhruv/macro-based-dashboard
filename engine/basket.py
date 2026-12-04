"""
The monthly basket: which sectors lead, which companies to own, what to sell.

Used by both the live run and the backtest, so the backtest tests the same
rules the site applies.

ONCE A MONTH
  1. Rank sectors on 6-month and 3-month strength against the index and on how
     many members are above their 200-day average. The top 3 are "leading".
     The bottom ones, if weak and still falling, are "avoid".
  2. Score every company that passes the gates:
        final = 50% fundamental quality + 30% value + 20% technical
  3. Keep what you hold while it passes the hold rules. A slipping rank alone
     only sells a position that has been held 6 months and has fallen into the
     bottom half of the eligible companies. Without this the basket turned over
     about 6 of 10 names a month in testing: a swing trade, not a 6-12 month
     hold.
  4. Fill the empty slots, up to 10, with the best-ranked companies from the
     leading sectors, at most 4 per sector. If those run out, the next-ranked
     sectors are used, never an avoid sector.
  5. Anything left over stays in cash. It never buys a weak name to fill a slot.

BETWEEN MONTHS
  Nothing is bought. Only the crash stop (25% under the entry, a standing order
  with your broker) can sell.

GATES FOR A NEW BUY        all must pass
  financial gate; HOLDING UP (below); analysts not cutting estimates by 7% or
  more; not "priced for perfection"; sector not in the avoid zone.

  HOLDING UP is judged against the index, not in absolute terms, so in a weak
  market a stock that falls less than the market still qualifies:
    - price at or above 97% of its 200-day average
    - no more than 30% below its 52-week high
    - 6-month return no worse than the index's minus 5 points
    - no new 52-week low in the last 3 months
  An earlier version demanded an absolute rise over 6 months, a price above
  the 50-day average and a rising 200-day average. In a correction that threw
  out most good companies, including the ones holding up best.

WEAK MARKET
  When the index is below a falling 200-day average, the basket is capped at
  5 positions and new buys come only from leading sectors. It still buys the
  strongest names; it just holds more cash.

HOLD RULES                 any failure sells at the next monthly review
  financial gate, close above 92% of the 200-day average, analysts not
  cutting estimates, sector not in the avoid zone; and, after 6 months held,
  rank within the top half of eligible companies.

  Entry rules are deliberately stricter than hold rules. If they were the same,
  a stock hovering at the line would be bought and sold every month.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

CFG = dict(
    n_positions=10, max_per_sector=4, n_leading=3,
    hold_top_frac=0.5,        # keep while in the top half of eligible companies
    hold_top_min=20,          # ...or the top 20, whichever is larger
    rank_sell_after_days=182, # a slipping rank cannot sell anything held under 6 months
    crash_stop=0.25, hold_trend=0.92,
    entry_trend=0.97,          # price at least 97% of its 200-day average
    max_dd_high=0.30,          # at most 30% below the 52-week high
    min_rel_6m=-0.05,          # 6-month return no worse than index - 5 points
    weak_market_max=5,         # basket cap while the index is in a downtrend
    w_quality=0.50, w_value=0.30, w_tech=0.20,
    buy_up_to=0.05,           # do not chase more than 5% above the review price
)


# ---------------------------------------------------------------- technicals

def clean_calendar(ohlcv: dict, tickers: list, min_cov: float = 0.2):
    """Drop dates that almost none of the universe traded: rows that carry
    only the index (a holiday or special session the index feed reports).
    A partly filled day is KEPT: each stock is measured on its own trading
    days, and stocks the source has not updated yet carry their previous
    close. Dropping a partly filled latest day would move the run's date
    backwards. Coverage is measured against how many tickers traded in the
    surrounding month, so newer listings do not count as gaps.
    Returns (cleaned ohlcv, list of dropped dates)."""
    close = ohlcv["Close"]
    cols = [t for t in tickers if t in close.columns]
    if not cols:
        return ohlcv, []
    n = close[cols].notna().sum(axis=1)
    typical = n.rolling(21, min_periods=1, center=True).max()
    keep = n >= min_cov * typical
    dropped = list(close.index[~keep])
    if not dropped:
        return ohlcv, []
    return {k: v.loc[keep.reindex(v.index, fill_value=False)] for k, v in ohlcv.items()}, dropped


GAP_FILL = 5      # a stock missing up to 5 sessions carries its last price through


def tech_frames(close: pd.DataFrame, high: pd.DataFrame | None = None,
                low: pd.DataFrame | None = None) -> dict:
    """Every rolling series the rules need, for all tickers.

    Each stock is measured on its OWN trading days (its prices with the gaps
    taken out), then laid back onto the shared calendar. A date the stock did
    not trade, an extra index-only session, or a day Yahoo split in two can
    then never blank its 200-day average or 52-week high. Values carry over a
    gap of up to GAP_FILL sessions, so the latest date still has a reading."""
    idx = close.index
    names = ("ma20", "ma50", "ma200", "ma50_prev", "ma200_prev", "hi52", "lo_recent",
             "lo_older", "r3", "r6", "r12_1", "atr")
    cols = {k: {} for k in names}
    for t in close.columns:
        s = close[t].dropna()
        s = s[~s.index.duplicated(keep="last")]
        if s.empty:
            continue
        ma50 = s.rolling(50, min_periods=50).mean()
        ma200 = s.rolling(200, min_periods=200).mean()
        out = {
            "ma20": s.rolling(20, min_periods=20).mean(),
            "ma50": ma50, "ma200": ma200,
            "ma50_prev": ma50.shift(12), "ma200_prev": ma200.shift(21),
            "hi52": s.rolling(252, min_periods=252).max(),
            "lo_recent": s.rolling(63, min_periods=63).min(),
            "lo_older": s.shift(63).rolling(189, min_periods=189).min(),
            "r3": s / s.shift(63) - 1,
            "r6": s / s.shift(126) - 1,
            "r12_1": s.shift(21) / s.shift(252) - 1,   # 12 months, skipping the last one
        }
        prev = s.shift(1)
        if high is not None and low is not None and t in high.columns and t in low.columns:
            h = high[t].reindex(s.index).fillna(s)
            lo = low[t].reindex(s.index).fillna(s)
            tr = np.maximum(h - lo, np.maximum((h - prev).abs(), (lo - prev).abs()))
        else:
            tr = (s - prev).abs()
        out["atr"] = tr.rolling(14, min_periods=14).mean()
        for k, v in out.items():
            cols[k][t] = v
    f = {"close": close.ffill(limit=GAP_FILL)}
    for k in names:
        df = pd.DataFrame(cols[k], columns=close.columns) if cols[k] else \
            pd.DataFrame(index=idx, columns=close.columns, dtype=float)
        f[k] = df.reindex(idx).ffill(limit=GAP_FILL)
    return f


def tech_at(f: dict, date, bench_r6: float | None = None) -> pd.DataFrame:
    """Technical state of every ticker on one date. bench_r6 is the index's
    6-month return, for the relative test."""
    i = f["close"].index.get_indexer([pd.Timestamp(date)], method="pad")[0]
    row = {k: v.iloc[i] for k, v in f.items()}
    d = pd.DataFrame(row)
    px = d["close"]
    d["dd_high"] = px / d["hi52"] - 1
    d["ext"] = (px - d["ma20"]) / d["atr"].replace(0, np.nan)
    d["dist200"] = px / d["ma200"] - 1
    d["rel6"] = d["r6"] - (bench_r6 or 0.0)
    # "Holding up": four checks, all required.
    d["trend_ok"] = (
        (px >= d["ma200"] * CFG["entry_trend"])
        & (d["dd_high"] >= -CFG["max_dd_high"])
        & (d["rel6"] >= CFG["min_rel_6m"])
        & (d["lo_recent"] > d["lo_older"])
    )
    d["hold_ok"] = px > d["ma200"] * CFG["hold_trend"]
    d["has_history"] = d["ma200"].notna() & d["r12_1"].notna()
    return d


def trend_reason(r: pd.Series) -> str:
    if r.get("close", np.nan) < r.get("ma200", np.nan) * CFG["entry_trend"]:
        return f"{abs(r['dist200']):.0%} below its 200-day average"
    if r.get("dd_high", 0) < -CFG["max_dd_high"]:
        return f"{abs(r['dd_high']):.0%} below its 52-week high"
    if r.get("rel6", 0) < CFG["min_rel_6m"]:
        return f"lagging the index by {abs(r['rel6']):.0%} over six months"
    return "made a new 52-week low in the last three months"


# ---------------------------------------------------------------- sectors

def sector_scores(tech: pd.DataFrame, sector_of: dict[str, str], bench_r3: float,
                  bench_r6: float, min_names: int = 8) -> pd.DataFrame:
    """Equal-weight sector strength. Leading = top n_leading. Avoid = weak and
    still falling. Everything else neutral."""
    rows = []
    for sec in sorted(set(sector_of.values())):
        m = [t for t, s in sector_of.items() if s == sec and t in tech.index
             and bool(tech.loc[t, "has_history"])]
        if len(m) < min_names:
            continue
        t = tech.loc[m]
        rows.append({"sector": sec, "members": len(m),
                     "rs_6m": float(t["r6"].mean() - bench_r6),
                     "rs_3m": float(t["r3"].mean() - bench_r3),
                     "breadth": float((t["close"] > t["ma200"]).mean() * 100)})
    df = pd.DataFrame(rows).set_index("sector") if rows else pd.DataFrame()
    if df.empty:
        return df
    df["score"] = (0.45 * df["rs_6m"].rank(pct=True) + 0.25 * df["rs_3m"].rank(pct=True)
                   + 0.30 * df["breadth"].rank(pct=True)) * 100
    df = df.sort_values("score", ascending=False)
    df["rank"] = range(1, len(df) + 1)
    n = len(df)
    zone, why = [], []
    for sec, r in df.iterrows():
        if r["rank"] <= CFG["n_leading"]:
            zone.append("leading")
            why.append(f"top {CFG['n_leading']} on strength and breadth")
        elif r["rank"] > n - 2 and r["rs_6m"] < 0 and r["rs_3m"] < 0 and r["breadth"] < 40:
            zone.append("avoid")
            why.append(f"lagging the index over 3 and 6 months, only {r['breadth']:.0f}% above the 200-day")
        else:
            zone.append("neutral")
            why.append("middle of the pack")
    df["zone"], df["reason"] = zone, why
    df["score"] = df["score"].round(1)
    return df


# ---------------------------------------------------------------- scoring

def score(cands: pd.DataFrame) -> pd.DataFrame:
    """
    cands: one row per company with columns quality, value (either may be
    None), r12_1_rel, r6_rel, ext. Adds tech and final.

    Missing quality or value is scored as 50 (neutral): unknown is neither
    rewarded nor punished. The live run only reaches this point with a known
    quality score; the price-only backtest has neither.
    """
    d = cands.copy()
    if d.empty:
        d["tech"] = d["final"] = []
        return d
    mom12 = d["r12_1_rel"].rank(pct=True).fillna(0.5) * 100
    mom6 = d["r6_rel"].rank(pct=True).fillna(0.5) * 100
    ext = d["ext"].astype(float)
    stretch = (100 - (ext.clip(lower=0) / 3.0 * 100)).clip(0, 100).fillna(50)
    d["tech"] = (0.5 * mom12 + 0.2 * mom6 + 0.3 * stretch).round(1)
    q = d["quality"].astype(float).fillna(50) if "quality" in d else 50.0
    v = d["value"].astype(float).fillna(50) if "value" in d else 50.0
    d["final"] = (CFG["w_quality"] * q + CFG["w_value"] * v + CFG["w_tech"] * d["tech"]).round(1)
    return d.sort_values("final", ascending=False)


# ---------------------------------------------------------------- decisions

def rebalance(ranked: pd.DataFrame, holdings: dict[str, dict], zones: dict[str, str],
              sector_order: list[str], market_ok: bool, as_of: str) -> dict:
    """
    ranked:   scored companies (index = ticker), sorted best first, with columns
              sector, final, buy_ok (bool), buy_block (str), hold_ok (bool),
              hold_block (str). Must include every current holding that still
              has data.
    holdings: {ticker: position with "date" (entry date, YYYY-MM-DD)}
    Returns {"keep": [...], "sell": [(ticker, reason)], "buy": [...],
             "rank": {ticker: rank among hold-eligible}, "empty": int, "note": str}
    """
    C = CFG
    hold_pool = ranked[ranked["hold_ok"]]
    hold_rank = {t: i + 1 for i, t in enumerate(hold_pool.index)}
    cutoff = max(C["hold_top_min"], int(len(hold_pool) * C["hold_top_frac"]))
    today = pd.Timestamp(as_of)

    keep, sell = [], []
    for t in holdings:
        if t not in ranked.index:
            sell.append((t, "no price or financial data this month"))
        elif not bool(ranked.loc[t, "hold_ok"]):
            sell.append((t, ranked.loc[t, "hold_block"] or "failed a hold rule"))
        elif (hold_rank[t] > cutoff and (today - pd.Timestamp(holdings[t]["date"])).days
              >= C["rank_sell_after_days"]):
            sell.append((t, f"held over 6 months and dropped to rank {hold_rank[t]} "
                            f"of {len(hold_pool)}, outside the top {cutoff}"))
        else:
            keep.append(t)

    per_sector: dict[str, int] = {}
    for t in keep:
        s = ranked.loc[t, "sector"]
        per_sector[s] = per_sector.get(s, 0) + 1

    cap = C["n_positions"] if market_ok else C["weak_market_max"]
    slots = max(0, cap - len(keep))
    buy, note = [], ""
    if not market_ok:
        note = (f"market in a downtrend: basket capped at {cap} positions, "
                "new buys from leading sectors only")
    if slots > 0:
        sold = {t for t, _ in sell}
        usable = [s for s in sector_order if zones.get(s) != "avoid"]
        lead = [s for s in usable if zones.get(s) == "leading"]
        rest = [s for s in usable if zones.get(s) != "leading"] if market_ok else []
        for group in [lead] + [[s] for s in rest]:
            pool = ranked[ranked["buy_ok"] & ranked["sector"].isin(group)]
            for t in pool.index:
                if len(buy) >= slots:
                    break
                if t in holdings or t in sold or t in buy:
                    continue
                s = ranked.loc[t, "sector"]
                if per_sector.get(s, 0) >= C["max_per_sector"]:
                    continue
                buy.append(t)
                per_sector[s] = per_sector.get(s, 0) + 1
            if len(buy) >= slots:
                break
        if len(buy) < slots:
            note = ((note + "; ") if note else "") + (
                f"only {len(keep) + len(buy)} companies passed every gate; "
                f"{slots - len(buy)} slot(s) stay in cash")
    return {"keep": keep, "sell": sell, "buy": buy, "rank": hold_rank, "cutoff": cutoff,
            "empty": C["n_positions"] - len(keep) - len(buy), "note": note}


def crash_check(pos: dict, low: pd.Series | None, open_: pd.Series | None,
                close: pd.Series, after: str, through: str) -> tuple[str, float] | None:
    """
    Did the standing crash stop trigger between two runs? Checks daily lows,
    not weekly closes, because the stop sits with the broker. Fills at the stop,
    or at the day's open if the stock opened below it (a gap).
    """
    stop = pos["stop"]
    lo = (low if low is not None else close).loc[after:through]
    lo = lo[lo.index > pd.Timestamp(after)].dropna()
    hit = lo[lo <= stop]
    if hit.empty:
        return None
    day = hit.index[0]
    fill = stop
    if open_ is not None and day in open_.index and np.isfinite(open_.loc[day]):
        fill = min(stop, float(open_.loc[day]))
    return day.strftime("%Y-%m-%d"), round(float(fill), 2)
