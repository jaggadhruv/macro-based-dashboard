#!/usr/bin/env python3
"""
One command. Run this and nothing else.

    python run.py

Every run (weekly on GitHub):
  1. refreshes prices and, when due, financial statements
  2. applies the crash stop to the basket, using every day's low since last run
  3. in the first run of a new month: the MONTHLY REVIEW
       financial gate -> valuation -> technical score -> sell / keep / buy
  4. records the basket's value next to the index
  5. runs the price-only backtest
  6. writes the website data, serves it, opens the browser

    python run.py --market india   one market
    python run.py --offline        no downloads; use what is cached
    python run.py --no-serve       write files only
    python run.py --no-backtest    skip the backtest
    python run.py --check INFY.NS  one company: statements and every test
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import webbrowser
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from engine import backtest as BT
from engine import basket as B
from engine import book as bookmod
from engine import fundamentals as fund
from engine import valuation as VAL
from engine.forward import describe as fwd_describe
from engine.forward import fetch_forward, forward_score
from fetch.prices import DATA, load_ohlcv, tidy_dates, update_cache

CODE_VERSION = "2026-12-04i"   # shown on the page, so you can tell which code made a snapshot
from report.snapshot import emit
import universe as U

ROOT = Path(__file__).resolve().parent
BENCHMARK = {"india": "^NSEI", "us": "SPY"}
BENCH_NAME = {"india": "Nifty 50", "us": "S&P 500"}

CONFIG = {
    "stale_after_days": 4,
    # How often the published site refreshes. The page uses this to judge
    # staleness. Keep in step with the cron line in .github/workflows/update.yml.
    "refresh_every_days": 7,
}


# ---------------------------------------------------------------- data

def needs_refresh(market: str, stale_days: int, tickers: list[str] | None = None) -> tuple[bool, str]:
    path = DATA / f"{market}_close.parquet"
    if not path.exists():
        return True, "no cache yet"
    try:
        cached = tidy_dates(pd.read_parquet(path), market)
        last = cached.index[-1]
    except Exception as e:
        return True, f"cache unreadable ({e})"
    # Companies added to the universe files have no history yet: fetch them now,
    # not only when the rest of the file is due.
    missing = [t for t in (tickers or []) if t not in cached.columns]
    if missing:
        return True, (f"{len(missing)} tickers in the universe have no saved prices yet "
                      f"(e.g. {', '.join(missing[:5])})")
    # A date on a weekend or in the future cannot be a normal close: a damaged row.
    if last.weekday() >= 5 or last.normalize() > pd.Timestamp(datetime.now().date()):
        return True, f"cache ends on {last.date()}, which is not a trading day; re-downloading"
    age = (datetime.now() - last.to_pydatetime()).days
    if age > stale_days:
        return True, f"cache ends {last.date()} ({age} days old)"
    return False, f"cache current through {last.date()}"


def load_prices(market, tickers, args):
    bench = BENCHMARK[market]
    refresh, why = needs_refresh(market, CONFIG["stale_after_days"], tickers + [bench])
    if args.fresh:
        refresh, why = True, "--fresh requested"
    if args.offline:
        if refresh and "no cache" in why:
            print(f"  [1/6] offline and {why}: cannot continue for {market}")
            return None
        refresh = False
    if refresh:
        print(f"  [1/6] Prices: downloading ({why})")
        try:
            return update_cache(market, tickers + [bench], start=args.start,
                                incremental=not args.fresh)
        except Exception as e:
            print(f"        download failed: {e}")
    else:
        print(f"  [1/6] Prices: {why}")
    try:
        return load_ohlcv(market)
    except FileNotFoundError:
        print(f"        no price cache: skipping {market}")
        return None


def regime(bench: pd.Series | None, name: str) -> dict:
    """New buys need the index NOT to be in a downtrend: below its 200-day
    average AND that average falling. Requiring both stops the filter flipping
    on and off every week while the index sits near the line."""
    if bench is None or len(bench.dropna()) < 230:
        return {"ok": True, "label": "unknown", "detail": f"{name} data unavailable; not applied"}
    s = bench.dropna()
    ma = s.rolling(200).mean()
    px, m, m_prev = float(s.iloc[-1]), float(ma.iloc[-1]), float(ma.iloc[-22])
    d = px / m - 1
    falling = m < m_prev
    ok = not (px < m and falling)
    where = f"{name} is {abs(d):.1%} {'above' if d >= 0 else 'below'} its 200-day average"
    trend = "which is falling" if falling else "which is still rising"
    return {"ok": ok, "label": "healthy" if px >= m else ("weak" if ok else "downtrend"),
            "dist_200d": round(d, 4),
            "detail": f"{where}, {trend}. " + ("New buys are allowed at the monthly review."
                                                 if ok else "No new buys at the monthly review "
                                                 "until it recovers. Held positions keep their rules.")}


# ---------------------------------------------------------------- one market

def pct(v, d=0):
    return "n/a" if v is None or (isinstance(v, float) and not np.isfinite(v)) else f"{v * 100:+.{d}f}%"


def process_market(market: str, args) -> bool:
    C = B.CFG
    tickers = U.tickers(market)
    n_listed = len(tickers)
    # A stock the basket holds stays in the run even if it was removed from the
    # list, so its stop and value are tracked; the next monthly review sells it.
    held_out = [t for t in bookmod.load(market)["open"] if t not in set(tickers)]
    tickers = tickers + held_out
    print(f"\n{'=' * 64}\n{market.upper()}  |  {n_listed} companies "
          f"(from {U.FILES[market].relative_to(ROOT)})\n{'=' * 64}")
    ohlcv = load_prices(market, tickers, args)
    if ohlcv is None:
        print(f"::error::{market.upper()}: no price data could be downloaded or loaded")
        return False
    if args.as_of:                                # testing aid: replay an earlier date
        ohlcv = {k: v.loc[:args.as_of] for k, v in ohlcv.items()}
    ohlcv, odd_days = B.clean_calendar(ohlcv, tickers)
    close = ohlcv["Close"]
    if close.empty:
        print(f"::error::{market.upper()}: the price file has no usable dates")
        return False
    as_of_ts = close.index[-1]
    as_of = as_of_ts.strftime("%Y-%m-%d")
    bname = BENCHMARK[market]
    bench = close[bname].dropna() if bname in close.columns else None
    warnings = []
    have = close[[t for t in tickers if t in close.columns]].iloc[-1].notna().sum()
    usual = close[[t for t in tickers if t in close.columns]].iloc[-21:].notna().sum(axis=1).max()
    if usual and have < 0.8 * usual:
        warnings.append(f"The latest day ({as_of}) has prices for only {have} of {usual} companies "
                        "so far; the others use their previous close until the source catches up.")
    recent_odd = [d for d in odd_days if d >= close.index[-1] - pd.Timedelta(days=400)]
    if recent_odd:
        warnings.append(f"Ignored {len(recent_odd)} date(s) in the last year with prices for almost no "
                        "stocks (index-only sessions): "
                        + ", ".join(d.strftime("%Y-%m-%d") for d in recent_odd[-5:]))

    # ---- tickers that stopped trading (renamed, merged, delisted)
    recent = close.iloc[-20:]
    dead = [t for t in tickers if t not in close.columns or recent[t].notna().sum() == 0]
    short = [t for t in tickers if t not in dead and close[t].notna().sum() < 300]
    if dead:
        warnings.append(f"{len(dead)} tickers have no recent prices and are skipped (probably "
                        f"renamed, merged or delisted; update universe/{market}.csv): " + ", ".join(dead))
    if short:
        warnings.append(f"{len(short)} tickers have under 300 days of prices and cannot be "
                        "scored yet: " + ", ".join(short[:12]))
    live = [t for t in tickers if t not in dead]

    # ---- statements first: each company's sector comes with them (Yahoo's sector)
    print("  [2/6] Statements, sectors and technical state")
    recs, w = fund.load_all(market, live, offline=args.offline)
    warnings += w
    for t in tickers:
        recs.setdefault(t, None)
    sector_of = U.sector_map(tickers, recs)
    sector_live = {t: sector_of[t] for t in live if sector_of[t] != U.UNCLASSIFIED}
    unclassified = [t for t in live if sector_of[t] == U.UNCLASSIFIED and t not in held_out]
    if held_out:
        warnings.append(f"Held but no longer in universe/{market}.csv: {', '.join(held_out)}. "
                        "Kept and tracked until the next monthly review sells it.")
    if unclassified:
        warnings.append(f"{len(unclassified)} companies have no sector yet (their statements have "
                        "not downloaded) and are left out until they do: "
                        + ", ".join(unclassified[:12]) + (" ..." if len(unclassified) > 12 else ""))
    sub = lambda f: ohlcv[f][[t for t in live if t in ohlcv[f].columns]] if f in ohlcv else None
    frames = B.tech_frames(close[live], sub("High"), sub("Low"))
    if bench is not None and len(bench) > 260:
        b3 = float(bench.iloc[-1] / bench.iloc[-64] - 1)
        b6 = float(bench.iloc[-1] / bench.iloc[-127] - 1)
        b12 = float(bench.iloc[-22] / bench.iloc[-253] - 1)
    else:
        b3 = b6 = b12 = 0.0
    tech = B.tech_at(frames, as_of_ts, b6)
    n_hist = int(tech["has_history"].sum()) if "has_history" in tech else 0
    if live and n_hist < 0.5 * len(live):
        # Say exactly what is wrong with the price file, on the page itself.
        last = close[live].iloc[-260:]
        filled = last.notna().mean()
        msg = (f"Price history problem: only {n_hist} of {len(live)} live tickers have a full "
               f"year. The file has {len(close)} dates from {close.index[0].date()} to "
               f"{close.index[-1].date()}; over its last 260 dates the median stock has a "
               f"price on {filled.median():.0%} of them. Missing 200-day average for "
               f"{int(tech['ma200'].isna().sum())}, missing 12-month return for "
               f"{int(tech['r12_1'].isna().sum())}. If this repeats, run the workflow by hand "
               "with 'Download all prices again' ticked.")
        warnings.append(msg)
        print("        " + msg)
    reg = regime(bench, BENCH_NAME[market])
    sec = B.sector_scores(tech, sector_live, b3, b6)
    zones = sec["zone"].to_dict() if not sec.empty else {}
    order = list(sec.index)
    print(f"        market {reg['label']}  |  leading: "
          + ", ".join(s for s in order if zones.get(s) == "leading"))

    # ---- financial gate
    print("  [3/6] Financial gate, valuation, analysts")
    bad_rows = []                                 # companies whose data broke a step

    def guard(t, what, fn, fallback):
        try:
            return fn()
        except Exception as e:
            bad_rows.append(f"{t} ({what}: {type(e).__name__}: {str(e)[:80]})")
            return fallback

    def _price_at_fetch(t, r):
        when = pd.Timestamp(r["fetched"])
        if when.tzinfo is not None:
            when = when.tz_convert(None)
        s = close[t].loc[:when].dropna()
        r["price_at_fetch"] = float(s.iloc[-1]) if len(s) else None

    for t, r in recs.items():                     # price on the day statements were fetched
        if r and r.get("ok") and r.get("fetched") and t in close.columns:
            guard(t, "price on fetch day", lambda: _price_at_fetch(t, r), None)
    fa = {t: guard(t, "financial gate", lambda: fund.evaluate(recs.get(t), market, sector_of.get(t)),
                   fund.evaluate(None, market, sector_of.get(t))) for t in tickers}
    judged = [t for t in tickers if fa[t]["kind"] is not None]
    passed = [t for t in tickers if fa[t]["passed"]]
    print(f"        {len(passed)} of {len(tickers)} pass  ({len(judged)} had usable statements)")
    if len(judged) < len(tickers) * 0.5:
        warnings.append(f"Usable statements for only {len(judged)} of {len(tickers)} companies. "
                        "The choice is narrower than it should be.")

    book = bookmod.load(market)
    held = list(book["open"].keys())

    px_now = {t: float(close[t].dropna().iloc[-1]) for t in live if close[t].notna().any()}
    pe = {t: guard(t, "P/E", lambda: VAL.pe_now(recs.get(t), px_now.get(t)), None) for t in judged}
    sec_pe = VAL.sector_medians(pe, {t: sector_of[t] for t in judged})

    # Companies that missed the financial gate by a single test are scored too,
    # so the page can show them as "missed by one test".
    near_fin = [t for t in judged if not fa[t]["passed"] and len(fa[t]["reasons"]) == 1
                and not fa[t]["reasons"][0].startswith("too little data")]
    need = sorted(set(passed) | set(held) | set(near_fin))
    fwd, val = {}, {}
    no_fwd = {"fwd_score": None, "fwd_reject": None, "coverage": "none",
              "summary": "no analyst coverage", "growth": None}
    for t in need:
        def _fwd():
            f = fetch_forward(t, price=px_now.get(t), cache_only=args.offline)
            if not f.get("ok"):
                return dict(no_fwd)
            return {**forward_score(f), "summary": fwd_describe(f), "growth": f.get("fwd_growth")}
        fwd[t] = guard(t, "analyst data", _fwd, dict(no_fwd))
        val[t] = guard(t, "valuation", lambda: VAL.value_score(
            pe.get(t), VAL.growth_for_peg(fa[t]["metrics"].get("ni_cagr"), fwd[t]["growth"],
                                          fwd[t]["coverage"]),
            sec_pe.get(sector_of.get(t))), VAL.value_score(None, None, None))

    # ---- score every company that could be bought or is held
    rows = []
    for t in need:
        if t not in tech.index or not bool(tech.loc[t, "has_history"]):
            continue
        tr = tech.loc[t]
        rows.append({"ticker": t, "sector": sector_of[t], "quality": fa[t]["score"],
                     "value": val[t]["value"], "r12_1_rel": tr["r12_1"] - b12,
                     "r6_rel": tr["r6"] - b6, "ext": tr["ext"]})
    ranked = B.score(pd.DataFrame(rows).set_index("ticker")) if rows else pd.DataFrame()

    # One share class per company (GOOGL/GOOG, FOXA/FOX, NWSA/NWS): keep a held
    # one if there is one, otherwise the better ranked, and drop the other.
    if len(ranked):
        def _co(t):
            return ((recs.get(t) or {}).get("name") or "").strip().lower() or t
        keep, seen = [], {}
        for t in sorted(ranked.index, key=lambda x: (x not in held, list(ranked.index).index(x))):
            c = _co(t)
            if c in seen:
                continue
            seen[c] = t
            keep.append(t)
        if len(keep) < len(ranked):
            ranked = ranked.loc[[t for t in ranked.index if t in set(keep)]]

    buy_ok, buy_block, blocks_of, hold_ok, hold_block = {}, {}, {}, {}, {}
    for t in ranked.index:
        tr, a, v, f = tech.loc[t], fa[t], val[t], fwd[t]
        avoid = zones.get(sector_of[t]) == "avoid"
        b = []
        if t in held_out:
            b.append(f"not in universe/{market}.csv")
        if not a["passed"]:
            b.append("financial gate: " + ("; ".join(a["reasons"][:2]) or "no data"))
        if not bool(tr["trend_ok"]):
            b.append("not holding up: " + B.trend_reason(tr))
        if f["fwd_reject"]:
            b.append("analysts: " + f["fwd_reject"])
        if v["exclude"]:
            b.append(v["exclude"])
        if avoid:
            b.append("sector in the avoid zone")
        buy_ok[t], buy_block[t], blocks_of[t] = not b, "; ".join(b), b
        h = []
        if t in held_out:
            h.append(f"no longer in universe/{market}.csv")
        if a["kind"] is not None and not a["passed"]:   # judged and failed; a data gap never sells
            h.append("no longer passes the financial gate: " + "; ".join(a["reasons"][:2]))
        if not bool(tr["hold_ok"]):
            h.append(f"closed {abs(tr['dist200']):.0%} below its 200-day average "
                     f"(limit {1 - C['hold_trend']:.0%})")
        if f["fwd_reject"]:
            h.append("analysts: " + f["fwd_reject"])
        if avoid:
            h.append("its sector moved to the avoid zone")
        hold_ok[t], hold_block[t] = not h, "; ".join(h)
    if len(ranked):
        ranked["buy_ok"] = pd.Series(buy_ok)
        ranked["buy_block"] = pd.Series(buy_block)
        ranked["hold_ok"] = pd.Series(hold_ok)
        ranked["hold_block"] = pd.Series(hold_block)
        ranked["overall_rank"] = range(1, len(ranked) + 1)

    def why(t):
        m, v = fa[t]["metrics"], val[t]
        ret_cap = m.get("roce_avg", m.get("roe_avg"))
        parts = [f"Sales {pct(m.get('rev_cagr'))} a year, profit {pct(m.get('ni_cagr'))}, "
                 f"{'return on equity' if fa[t]['kind'] == 'financial' else 'return on capital'} "
                 f"{'n/a' if ret_cap is None else f'{ret_cap:.0%}'}"]
        if v["pe"] is not None:
            parts.append(f"P/E {v['pe']:.0f}" + (f" for {v['growth']:.0%} growth (PEG {v['peg']:.1f})"
                                                 if v["peg"] is not None else "") + f": {v['label']}")
        if t in tech.index:
            parts.append(f"{pct(tech.loc[t, 'r12_1'] - b12)} vs the index over 12 months")
        return "; ".join(parts)

    def note(t):
        if t not in tech.index:
            return None
        tr = tech.loc[t]
        if tr["ext"] >= 2.5:
            return (f"Stretched: {tr['ext']:.1f} daily ranges above its 20-day average. "
                    f"Consider buying half now and half nearer {tr['ma20']:,.2f}.")
        if tr["dd_high"] <= -0.12:
            return f"{abs(tr['dd_high']):.0%} below its 52-week high."
        return None

    info = {}
    for t in ranked.index:
        r = ranked.loc[t]
        info[t] = {"sector": sector_of[t], "rank": int(r["overall_rank"]), "final": float(r["final"]),
                   "quality": fa[t]["score"], "value": val[t]["value"], "tech": float(r["tech"]),
                   "why": guard(t, "summary text", lambda: why(t), "")}
    if bad_rows:
        warnings.append(f"{len(bad_rows)} companies hit a data error in one step and were judged "
                        "without it (please report): " + "; ".join(bad_rows[:6]))
        for b in bad_rows[:6]:
            print("        data error: " + b)

    # ---- book: crash stops, then the monthly review if due
    print("  [4/6] Basket")
    # The book only moves forward in time. If this run's prices end before the
    # book's last update (a data source that lags, or a day dropped as
    # incomplete), leave the book exactly as it is and say so, rather than stop.
    frozen = bool(book["last_run"]) and as_of < book["last_run"]
    if frozen:
        warnings.append(f"Prices end {as_of}, before the basket's last update {book['last_run']}. "
                        "The basket was left unchanged this run; it updates on the next run "
                        "with newer prices.")
        print("        " + warnings[-1])
    else:
        book = bookmod.begin(book, as_of)
    low, opn = ohlcv.get("Low"), ohlcv.get("Open")

    def check(t, pos):
        if t not in close.columns:
            return None
        return B.crash_check(pos, low[t] if low is not None and t in low.columns else None,
                             opn[t] if opn is not None and t in opn.columns else None,
                             close[t], book["last_run"], as_of)

    stopped = [] if frozen else bookmod.crash_stops(book, as_of, check)
    for t in stopped:
        print(f"        crash stop: {t}")
    review = None
    if not frozen and bookmod.review_due(book, as_of):
        if ranked.empty:
            warnings.append("Monthly review skipped: no company could be scored.")
        else:
            dec = B.rebalance(ranked, book["open"], zones, order, reg["ok"], as_of)
            review = bookmod.apply_review(book, as_of, dec, px_now, info, reg["ok"],
                                          C["crash_stop"], C["n_positions"])
            print(f"        monthly review: kept {len(dec['keep'])}, sold {len(dec['sell'])}, "
                  f"bought {len(review['bought'])}, {review['empty']} slot(s) in cash")
    if not frozen:
        bookmod.finish(book, as_of, px_now, float(bench.iloc[-1]) if bench is not None else None)
        bookmod.save(market, book)
    last = book["reviews"][0] if book["reviews"] else None

    # ---- site data
    print("  [5/6] Writing site data")
    nav = bookmod.value(book, px_now)

    def detail(t):
        a, v, f = fa[t], val.get(t, {}), fwd.get(t, {})
        m = a["metrics"]
        tr = tech.loc[t] if t in tech.index else None
        return {"ticker": t, "name": a.get("name"), "sector": sector_of.get(t),
                "zone": zones.get(sector_of.get(t)), "price": px_now.get(t),
                "final": info.get(t, {}).get("final"), "rank": info.get(t, {}).get("rank"),
                "quality": a["score"], "value": v.get("value"), "tech": info.get(t, {}).get("tech"),
                "pe": v.get("pe"), "peg": v.get("peg"), "rel_pe": v.get("rel_pe"),
                "sector_pe": v.get("sector_pe"), "value_label": v.get("label"),
                "rev_cagr": m.get("rev_cagr"), "ni_cagr": m.get("ni_cagr"),
                "ret_cap": m.get("roce_avg", m.get("roe_avg")), "cash_conv": m.get("cash_conv"),
                "nd_ebitda": m.get("nd_ebitda"), "kind": a["kind"],
                "fwd": f.get("summary"), "coverage": f.get("coverage"),
                "r12_rel": None if tr is None else float(tr["r12_1"] - b12),
                "ext": None if tr is None else float(tr["ext"]),
                "dist200": None if tr is None else float(tr["dist200"]),
                "why": info[t]["why"] if t in info else (why(t) if t in val else None),
                "note": note(t)}

    basket = []
    for t, p in book["open"].items():
        d = detail(t)
        is_new = last is not None and p["date"] == last["date"]
        warn = hold_block.get(t) or None
        d.update(entry=p["entry"], entry_date=p["date"], stop=p["stop"],
                 ret=round(px_now.get(t, p["last"]) / p["entry"] - 1, 4),
                 weight=round(p["units"] * px_now.get(t, p["last"]) / nav, 4) if nav else None,
                 new=is_new, buy_up_to=round(p["entry"] * (1 + C["buy_up_to"]), 2) if is_new else None,
                 warn=warn)
        basket.append(d)
    basket.sort(key=lambda x: (x["rank"] is None, x["rank"] or 0))

    runners = []
    if len(ranked):
        for t in ranked[ranked["buy_ok"]].index:
            if t in book["open"]:
                continue
            runners.append(detail(t))
            if len(runners) >= 10:
                break
    near = []
    if len(ranked):
        for t in ranked.index:
            if t in book["open"] or len(blocks_of.get(t, [])) != 1:
                continue
            d = detail(t)
            d["block"] = blocks_of[t][0]
            near.append(d)
            if len(near) >= 15:
                break

    # ---- funnel: how many companies each gate removes, in order
    funnel, left = [], [t for t in tickers]
    def step(label, keep_fn):
        nonlocal left
        out = [t for t in left if not keep_fn(t)]
        left = [t for t in left if keep_fn(t)]
        funnel.append({"step": label, "left": len(left), "removed": len(out)})
    step("Universe", lambda t: True)
    step("Has a year of prices", lambda t: t in tech.index and bool(tech.loc[t, "has_history"]))
    step("Usable statements", lambda t: fa[t]["kind"] is not None)
    step("Financial gate", lambda t: fa[t]["passed"])
    step("Holding up vs the index", lambda t: bool(tech.loc[t, "trend_ok"]))
    step("Analysts not cutting", lambda t: not fwd.get(t, {}).get("fwd_reject"))
    step("Not priced for perfection", lambda t: not val.get(t, {}).get("exclude"))
    step("Sector not in avoid zone", lambda t: zones.get(sector_of[t]) != "avoid")
    killers = {}
    for t in judged:
        for r in fa[t]["reasons"]:
            k = r.split(":")[0] if not r.startswith("missed") else "Missed 3+ softer tests"
            killers[k] = killers.get(k, 0) + 1
    trend_why = {}
    for t in passed:
        if t in tech.index and bool(tech.loc[t, "has_history"]) and not bool(tech.loc[t, "trend_ok"]):
            k = B.trend_reason(tech.loc[t]).split(" by ")[0]
            k = ("below its 200-day average" if "200-day" in k else
                 "far below its 52-week high" if "52-week high" in k else k)
            trend_why[k] = trend_why.get(k, 0) + 1

    since = [e for e in book["events"] if last and e["date"] > last["date"] and e["type"] == "SELL"]
    universe = []
    for t in tickers:
        a = fa[t]
        universe.append({"ticker": t, "sector": sector_of[t], "zone": zones.get(sector_of[t]),
                         "in_pool": a["passed"], "kind": a["kind"], "quality": a["score"],
                         "rev_cagr": a["metrics"].get("rev_cagr"), "ni_cagr": a["metrics"].get("ni_cagr"),
                         "ret_cap": a["metrics"].get("roce_avg", a["metrics"].get("roe_avg")),
                         "pe": pe.get(t), "value": val.get(t, {}).get("value"),
                         "value_label": val.get(t, {}).get("label"),
                         "in_basket": t in book["open"], "reasons": a["reasons"],
                         "soft_misses": a.get("soft_misses", []),
                         "years": a["years"], "as_of": a["as_of"], "stale": a["stale"],
                         "checks": [[c["name"], fund._fmt(c["value"], c["fmt"]), c["ok"], c["need"],
                                     c.get("hard", False)] for c in a["checks"]]})

    sectors = [{"sector": s, "rank": int(r["rank"]), "score": r["score"], "zone": r["zone"],
                "reason": r["reason"], "rs_6m": r["rs_6m"], "rs_3m": r["rs_3m"],
                "breadth": r["breadth"], "members": int(r["members"]),
                "in_pool": sum(1 for t in passed if sector_of.get(t) == s),
                "held": sum(1 for t in book["open"] if sector_of.get(t) == s)}
               for s, r in sec.iterrows()]

    y, m = int(as_of[:4]), int(as_of[5:7])
    nxt = datetime(y + (m == 12), m % 12 + 1, 1).strftime("%B %Y")
    now = datetime.now(timezone.utc)
    doc = {
        "market": market, "data_through": as_of,
        "generated_utc": now.strftime("%Y-%m-%d %H:%M UTC"),
        "generated_iso": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "code_version": CODE_VERSION,
        "config": {**CONFIG, **{k: C[k] for k in ("n_positions", "max_per_sector", "crash_stop",
                                                    "buy_up_to", "n_leading")}},
        "warnings": warnings, "regime": reg, "bench_name": BENCH_NAME[market],
        "counts": {"universe": n_listed, "judged": len(judged), "pool": len(passed),
                   "eligible": int(ranked["buy_ok"].sum()) if len(ranked) else 0,
                   "held": len(book["open"])},
        "review": last, "review_ran_today": review is not None, "next_review": nxt,
        "basket": basket, "cash": round(book["cash"] / nav, 4) if nav else None,
        "since_review": since, "runners_up": runners, "near_miss": near,
        "funnel": funnel,
        "fin_killers": sorted(([k, v] for k, v in killers.items()), key=lambda x: -x[1])[:8],
        "trend_killers": sorted(([k, v] for k, v in trend_why.items()), key=lambda x: -x[1]),
        "stats": bookmod.stats(book), "weeks": book["weeks"], "reviews": book["reviews"],
        "events": list(reversed(book["events"])), "closed": book["closed"],
        "sectors": sectors, "universe": universe,
    }
    emit(market, doc)

    # ---- backtest
    if not args.no_backtest:
        print("  [6/6] Backtest (price-only)")
        try:
            hi, lo = sub("High"), sub("Low")
            op = sub("Open")
            res = {"variants": {}}
            for key, use in (("leading", True), ("any", False)):
                res["variants"][key] = BT.run(close[live], hi, lo, op, bench, sector_live,
                                              use_sectors=use)
            res.update(market=market, bench_name=BENCH_NAME[market],
                       generated_iso=doc["generated_iso"], data_through=as_of)
            emit(f"backtest_{market}", res)
            s = res["variants"]["leading"].get("stats", {})
            if s:
                print(f"        strategy CAGR {s['strategy']['cagr']:.1%} vs index "
                      f"{s['index']['cagr']:.1%} vs equal weight {s['equal_weight']['cagr']:.1%}")
        except Exception as e:
            print(f"        backtest failed: {type(e).__name__}: {e}")
    return True


# ---------------------------------------------------------------- output

def print_headline(markets):
    for m in markets:
        f = ROOT / "docs" / "data" / f"{m}.json"
        if not f.exists():
            continue
        d = json.loads(f.read_text())
        s, r = d["stats"], d["review"]
        print(f"\n  {m.upper()}  data through {d['data_through']}  |  market {d['regime']['label']}"
              f"  |  basket {s['ret'] * 100:+.1f}% vs {d['bench_name']} "
              f"{(s['bench_ret'] or 0) * 100:+.1f}% since {s['started']}")
        if r:
            print(f"    Review {r['date']}: bought {len(r['bought'])}, sold {len(r['sold'])}, "
                  f"kept {len(r['kept'])}, cash slots {r['empty']}")
        for x in d["basket"]:
            tag = "NEW " if x["new"] else "    "
            print(f"    {tag}{x['ticker']:14s} {x['sector'][:18]:18s} score {x['final'] or 0:5.1f}"
                  f"  entry {x['entry']:>10,.2f}  now {x['price'] or 0:>10,.2f}  {x['ret'] * 100:+6.1f}%"
                  f"  stop {x['stop']:>10,.2f}")
        for e in d["since_review"]:
            print(f"    SOLD since review: {e['ticker']} {e.get('ret', 0) * 100:+.1f}%  {e.get('note', '')[:60]}")
        print(f"    Next review: first run in {d['next_review']}")


def check_one(ticker: str) -> None:
    market = "india" if ticker.upper().endswith((".NS", ".BO")) else "us"
    print(f"\n{ticker}  ({market} rules)\n")
    try:
        raw = fund.fetch_raw(ticker)
    except Exception as e:
        print(f"  Could not download statements: {e}")
        return
    raw["ok"] = True
    print("  years:", ", ".join(raw["years"]), "| sector:", raw.get("sector"))
    for k, v in raw["rows"].items():
        print(f"  {k:11s}", ["-" if x is None else f"{x:,.0f}" for x in v])
    a = fund.evaluate(raw, market)
    print(f"\n  RESULT: {'PASSES' if a['passed'] else 'FAILS'} the financial gate"
          f"   (quality score {a['score']})\n")
    for c in a["checks"]:
        mark = "  ?" if c["ok"] is None else (" ok" if c["ok"] else " NO")
        print(f"  {mark}  {c['name']:48s} {fund._fmt(c['value'], c['fmt']):>16s}   need {c['need']}")
    eps = VAL.eps_now(raw)
    if eps:
        print(f"\n  Earnings per share (latest year): {eps:,.2f}. P/E = today's price / {eps:,.2f}.")


def serve(port: int) -> None:
    import http.server
    import socketserver
    from functools import partial

    class H(http.server.SimpleHTTPRequestHandler):
        def end_headers(self):
            self.send_header("Cache-Control", "no-store, max-age=0")
            super().end_headers()

        def log_message(self, *a):
            pass

    for p in range(port, port + 10):
        try:
            with socketserver.TCPServer(("127.0.0.1", p),
                                        partial(H, directory=str(ROOT / "docs"))) as s:
                url = f"http://localhost:{p}"
                print(f"\n  Website: {url}   (Ctrl+C to stop)\n")
                threading.Timer(1.0, lambda: webbrowser.open(url)).start()
                s.serve_forever()
            return
        except OSError:
            continue
        except KeyboardInterrupt:
            print("\nStopped.")
            return


def main() -> None:
    ap = argparse.ArgumentParser(description="Refresh, review, update the basket, publish.")
    ap.add_argument("--market", choices=["india", "us", "both"], default="both")
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--no-serve", action="store_true")
    ap.add_argument("--no-backtest", action="store_true")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--max-age", type=int, default=None, metavar="DAYS")
    ap.add_argument("--check", metavar="TICKER", help="show one company's gate result")
    ap.add_argument("--as-of", default=None, help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.check:
        check_one(args.check)
        return
    if args.max_age is not None:
        CONFIG["stale_after_days"] = args.max_age

    markets = ["india", "us"] if args.market == "both" else [args.market]
    t0, done = time.time(), []
    for m in markets:
        try:
            if process_market(m, args):
                done.append(m)
        except Exception as e:
            import traceback
            print(f"\n  {m.upper()} failed: {type(e).__name__}: {e}")
            traceback.print_exc(limit=5)
            here = [fr for fr in traceback.extract_tb(e.__traceback__)
                    if str(ROOT) in fr.filename]
            where = (f" at {Path(here[-1].filename).relative_to(ROOT)} line {here[-1].lineno}"
                     f" ({here[-1].line})") if here else ""
            print(f"::error::{m.upper()} crashed: {type(e).__name__}: {str(e)[:300]}{where}")
    if not done:
        print("\nNothing was produced. Check the messages above.")
        sys.exit(1)

    print(f"\n{'=' * 64}\nDone in {time.time() - t0:.0f}s")
    print_headline(done)
    print("\n  A screen for your own research, not advice. Nothing is ordered or executed.")
    if not args.no_serve:
        serve(args.port)


if __name__ == "__main__":
    main()
