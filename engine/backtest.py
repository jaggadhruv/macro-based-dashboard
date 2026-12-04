"""
Price-only backtest of the monthly basket rules.

It replays the same functions the live run uses (sector ranking, technical
score, buy and hold gates, hold buffer, 10 positions, 4 per sector, crash
stop on daily lows, market filter) month by month over real price history.

WHAT IT CAN AND CANNOT TELL YOU
  It tests the price-based half of the system: does picking strong companies
  in leading sectors, with these entry, hold and exit rules, beat simply
  owning the index, or owning every company in the list equally?

  It cannot test the financial gate or the valuation penalty. Free data has no
  record of what the statements looked like in 2018, and using today's
  statements to choose 2018's stocks would quietly use the future. So in this
  backtest every company scores a neutral 50 on quality and value, and only the
  technical score ranks them.

  The company list is today's list. Companies that collapsed or were delisted
  before today are missing, which flatters every strategy tested, including the
  equal-weight comparison. Compare the strategy with that comparison rather
  than reading its return on its own.

  Costs: 0.2% on every buy and every sell. No tax.

Two strategy variants are run, so you can see whether the sector step earns
its place:
  leading sectors   the system as it runs live
  any sector        the same rules without the leading-sector restriction
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from engine import basket as B

COST = 0.002


def _stats(nav: pd.Series, bench: pd.Series | None = None) -> dict:
    nav = nav.dropna()
    if len(nav) < 3:
        return {}
    yrs = (nav.index[-1] - nav.index[0]).days / 365.25
    r = nav.pct_change().dropna()
    out = {
        "total": round(float(nav.iloc[-1] / nav.iloc[0] - 1), 4),
        "cagr": round(float((nav.iloc[-1] / nav.iloc[0]) ** (1 / yrs) - 1), 4) if yrs > 0 else None,
        "vol": round(float(r.std() * np.sqrt(12)), 4),
        "max_dd": round(float((nav / nav.cummax() - 1).min()), 4),
        "worst_month": round(float(r.min()), 4),
    }
    if bench is not None:
        b = bench.reindex(nav.index).pct_change().dropna()
        rr = r.reindex(b.index)
        out["months_beating"] = round(float((rr > b).mean()), 3)
    return out


def run(close: pd.DataFrame, high: pd.DataFrame | None, low: pd.DataFrame | None,
        open_: pd.DataFrame | None, bench: pd.Series, sector_of: dict[str, str],
        start: str | None = None, use_sectors: bool = True) -> dict:
    C = B.CFG
    tickers = [t for t in sector_of if t in close.columns]
    close = close[tickers]
    f = B.tech_frames(close, high[tickers] if high is not None else None,
                      low[tickers] if low is not None else None)
    bma = bench.rolling(200).mean()

    idx = close.index
    first = idx[0] + pd.Timedelta(days=400)
    if start:
        first = max(first, pd.Timestamp(start))
    months = pd.Series(idx[idx >= first]).groupby(
        pd.Series(idx[idx >= first]).dt.to_period("M")).first().tolist()
    if len(months) < 6:
        return {"error": "not enough history for a backtest (need about two years)"}

    cash, pos = 1.0, {}
    navs, log = {}, []
    stops = turnover = 0
    held_counts, cash_share = [], []

    def nav_at(d):
        return cash + sum(p["units"] * close.at[d, t] for t, p in pos.items()
                          if np.isfinite(close.at[d, t]))

    for k, d in enumerate(months):
        ds = d.strftime("%Y-%m-%d")
        # crash stops since the previous review
        if k > 0:
            prev = months[k - 1].strftime("%Y-%m-%d")
            for t in list(pos):
                hit = B.crash_check(pos[t], low[t] if low is not None else None,
                                    open_[t] if open_ is not None and t in open_ else None,
                                    close[t], prev, ds)
                if hit:
                    cash += pos[t]["units"] * hit[1] * (1 - COST)
                    log.append({"date": hit[0], "type": "STOP", "ticker": t,
                                "ret": round(hit[1] / pos[t]["entry"] - 1, 4)})
                    del pos[t]
                    stops += 1

        b = bench.loc[:d]
        b3 = float(b.iloc[-1] / b.iloc[-64] - 1)
        b6 = float(b.iloc[-1] / b.iloc[-127] - 1)
        tech = B.tech_at(f, d, b6)
        sec = B.sector_scores(tech, sector_of, b3, b6)
        zones = sec["zone"].to_dict() if not sec.empty else {}
        if not use_sectors:
            zones = {s: ("avoid" if z == "avoid" else "leading") for s, z in zones.items()}
        order = list(sec.index)
        market_ok = not (b.iloc[-1] < bma.loc[:d].iloc[-1] and
                         bma.loc[:d].iloc[-1] < bma.loc[:d].iloc[-22])

        t_ok = tech[tech["has_history"]]
        cands = pd.DataFrame({
            "sector": [sector_of[t] for t in t_ok.index],
            "r12_1_rel": t_ok["r12_1"] - float(b.iloc[-22] / b.iloc[-253] - 1),
            "r6_rel": t_ok["r6"] - b6, "ext": t_ok["ext"],
            "quality": np.nan, "value": np.nan,
        }, index=t_ok.index)
        ranked = B.score(cands)
        ranked["buy_ok"] = t_ok["trend_ok"].reindex(ranked.index).fillna(False).astype(bool)
        av = ranked["sector"].map(lambda s: zones.get(s) == "avoid")
        ranked["hold_ok"] = t_ok["hold_ok"].reindex(ranked.index).fillna(False).astype(bool) & ~av
        ranked["hold_block"] = np.where(av, "sector in avoid zone", "below 92% of its 200-day average")
        ranked["buy_block"] = ""

        dec = B.rebalance(ranked, pos, zones, order, market_ok, ds)
        for t, reason in dec["sell"]:
            px = close.at[d, t]
            px = px if np.isfinite(px) else pos[t]["entry"]
            cash += pos[t]["units"] * px * (1 - COST)
            log.append({"date": ds, "type": "SELL", "ticker": t, "reason": reason,
                        "ret": round(px / pos[t]["entry"] - 1, 4)})
            del pos[t]
            turnover += 1
        nav = nav_at(d)
        for t in dec["buy"]:
            px = close.at[d, t]
            amt = min(nav / C["n_positions"], cash)
            if not np.isfinite(px) or amt <= 1e-9:
                continue
            cash -= amt
            pos[t] = {"date": ds, "entry": px, "units": amt * (1 - COST) / px,
                      "stop": px * (1 - C["crash_stop"])}
            log.append({"date": ds, "type": "BUY", "ticker": t})
        navs[d] = nav_at(d)
        held_counts.append(len(pos))
        cash_share.append(cash / navs[d] if navs[d] else 0)

    strat = pd.Series(navs)
    bser = bench.reindex(strat.index, method="pad")
    bser = bser / bser.iloc[0]

    # equal weight over every company with a price, rebalanced monthly
    m_close = close.reindex(strat.index, method="pad")
    ew_r = m_close.pct_change().mean(axis=1, skipna=True).fillna(0)
    ew = (1 + ew_r).cumprod()

    yearly = {}
    for name, s in (("strategy", strat), ("index", bser), ("equal_weight", ew)):
        y = s.groupby(s.index.year).last()
        y0 = pd.concat([pd.Series([s.iloc[0]], index=[y.index[0] - 1]), y])
        yearly[name] = {int(k): round(float(v), 4) for k, v in (y0.pct_change().dropna()).items()}

    return {
        "from": strat.index[0].strftime("%Y-%m-%d"), "to": strat.index[-1].strftime("%Y-%m-%d"),
        "months": len(strat), "companies": len(tickers),
        "series": [{"d": d.strftime("%Y-%m-%d"), "s": round(float(a), 4), "b": round(float(b_), 4),
                    "e": round(float(c), 4)} for d, a, b_, c in zip(strat.index, strat, bser, ew)],
        "stats": {"strategy": _stats(strat, bser), "index": _stats(bser),
                  "equal_weight": _stats(ew, bser)},
        "yearly": yearly,
        "activity": {"crash_stops": stops, "sold_at_review": turnover,
                     "avg_positions": round(float(np.mean(held_counts)), 1),
                     "avg_cash": round(float(np.mean(cash_share)), 3),
                     "replaced_per_month": round(turnover / max(len(months) - 1, 1), 2)},
        "recent": log[-40:][::-1],
    }
