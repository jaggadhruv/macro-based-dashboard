#!/usr/bin/env python3
"""
One command. Run this and nothing else.

    python run.py

For each market it:
  1. refreshes prices and financial statements when they are stale
  2. applies the FINANCIAL GATE to every company  -> the quality pool
  3. applies the ENTRY GATE to the pool           -> buy / watch
  4. updates the BOOK (memory between runs)       -> buy / hold / sell + history
  5. writes the website data, serves it, opens the browser

    python run.py --market india   one market
    python run.py --fresh          force a full price re-download
    python run.py --offline        never download; use what is cached
    python run.py --no-serve       write files only
    python run.py --check INFY.NS  show the statements and gate result for one company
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

from engine import book as bookmod
from engine import fundamentals as fund
from engine.cycle import breadth_oscillator, cycle_signals
from engine.entry import entry_check
from engine.forward import describe as fwd_describe
from engine.forward import fetch_forward, forward_score
from engine.ranking import classify_zone, score_sectors
from engine.signals import group_state
from fetch.prices import DATA, coverage_report, load_ohlcv, update_cache
from report.snapshot import emit
from themes import INDIA_THEMES, US_THEMES, all_tickers

ROOT = Path(__file__).resolve().parent
BENCHMARK = {"india": "^NSEI", "us": "SPY"}
BENCH_NAME = {"india": "Nifty 50", "us": "S&P 500"}

CONFIG = {
    "stale_after_days": 4,
    # How often the published site refreshes. The page uses this to judge
    # staleness. Keep in step with the cron line in .github/workflows/update.yml.
    "refresh_every_days": 7,
    "max_weight": 0.10,          # largest suggested position, share of capital
    "risk_per_position": 0.01,   # capital at risk if the stop is hit
}


def needs_refresh(market: str, stale_days: int) -> tuple[bool, str]:
    path = DATA / f"{market}_close.parquet"
    if not path.exists():
        return True, "no cache yet"
    try:
        last = pd.read_parquet(path).index[-1]
    except Exception as e:
        return True, f"cache unreadable ({e})"
    age = (datetime.now() - last.to_pydatetime()).days
    if age > stale_days:
        return True, f"cache ends {last.date()} ({age} days old)"
    return False, f"cache current through {last.date()}"


def load_prices(market, tickers, args):
    bench = BENCHMARK[market]
    refresh, why = needs_refresh(market, CONFIG["stale_after_days"])
    if args.fresh:
        refresh, why = True, "--fresh requested"
    if args.offline:
        if refresh and "no cache" in why:
            print(f"  [1/5] offline and {why}: cannot continue for {market}")
            return None
        refresh = False
    if refresh:
        print(f"  [1/5] Prices: downloading ({why})")
        try:
            return update_cache(market, tickers + [bench], start=args.start,
                                incremental=not args.fresh)
        except Exception as e:
            print(f"        download failed: {e}")
    else:
        print(f"  [1/5] Prices: {why}")
    try:
        return load_ohlcv(market)
    except FileNotFoundError:
        print(f"        no price cache: skipping {market}")
        return None


def market_regime(bench: pd.Series | None, name: str) -> dict:
    """New buys are only allowed while the index is above its 200-day average.
    Buying good companies into a falling market is the commonest way a quality
    list still loses money."""
    if bench is None or len(bench.dropna()) < 210:
        return {"ok": True, "label": "unknown", "detail": f"{name} data unavailable; not applied"}
    s = bench.dropna()
    px, ma = float(s.iloc[-1]), float(s.rolling(200).mean().iloc[-1])
    d = px / ma - 1.0
    ok = px > ma
    return {"ok": ok, "label": "healthy" if ok else "weak", "dist_200d": round(d, 4),
            "detail": (f"{name} is {abs(d):.1%} {'above' if ok else 'below'} its 200-day average. "
                       + ("New buys are allowed." if ok else
                          "No new buys until it recovers. Existing holds keep their own stops."))}


def sector_table(themes: dict, prices: pd.DataFrame, bench) -> tuple[pd.DataFrame, dict]:
    inp = {}
    for name, members in themes.items():
        cols = [t for t in members if t in prices.columns]
        px = prices[cols].dropna(how="all")
        px = px.loc[:, px.notna().sum() >= 500]
        if px.shape[1] < 8:
            continue
        osc = breadth_oscillator(px)
        sig = cycle_signals(osc)
        in_cycle = bool(len(sig)) and sig.iloc[-1]["signal"] == "ENTRY"
        inp[name] = {"oscillator": osc, "in_cycle": in_cycle,
                     "group": group_state(px, list(px.columns), benchmark=bench)}
    ss = score_sectors(inp)
    if ss.empty:
        return ss, {}
    z = ss.apply(classify_zone, axis=1)
    ss["zone"], ss["reason"] = [a for a, _ in z], [b for _, b in z]
    return ss, {n: ss.loc[n, "zone"] for n in ss.index}


def process_market(market: str, args) -> bool:
    themes = INDIA_THEMES if market == "india" else US_THEMES
    tickers = all_tickers(themes)
    theme_of = {}
    for name, members in themes.items():
        for t in members:
            theme_of.setdefault(t, name)

    print(f"\n{'=' * 64}\n{market.upper()}  |  {len(tickers)} companies in {len(themes)} sectors\n{'=' * 64}")
    ohlcv = load_prices(market, tickers, args)
    if ohlcv is None:
        return False
    if args.as_of:                               # testing aid: replay an earlier date
        ohlcv = {k: v.loc[:args.as_of] for k, v in ohlcv.items()}
    prices = ohlcv["Close"]
    as_of = prices.index[-1].strftime("%Y-%m-%d")
    bench = prices[BENCHMARK[market]] if BENCHMARK[market] in prices.columns else None

    warnings = []
    cov = coverage_report(prices[[c for c in prices.columns if c in theme_of]])
    bad = cov[~cov["usable"]]
    if len(bad):
        warnings.append(f"{len(bad)} companies have too little price history and are skipped: "
                        + ", ".join(bad["ticker"].tolist()[:10]))
        print(f"        {warnings[-1]}")

    regime = market_regime(bench, BENCH_NAME[market])
    ss, zone_of = sector_table(themes, prices, bench)
    print(f"        market: {regime['label']}  |  sectors scored: {len(ss)}")

    # ---- financial gate -> pool
    print("  [2/5] Financial gate")
    recs, w = fund.load_all(market, tickers, offline=args.offline)
    warnings += w
    fa = {t: fund.evaluate(recs.get(t), market, theme_of.get(t)) for t in tickers}
    pool = [t for t in tickers if fa[t]["passed"]]
    judged = sum(1 for t in tickers if fa[t]["kind"] is not None)
    print(f"        {len(pool)} of {len(tickers)} pass  ({judged} had usable statements)")
    if judged < len(tickers) * 0.5:
        warnings.append(f"Usable financial statements for only {judged} of {len(tickers)} "
                        "companies. The pool is smaller than it should be.")

    # ---- entry gate
    print("  [3/5] Entry gate")
    need = set(pool) | set(bookmod.load(market)["open"].keys())
    ent = {}
    for t in need:
        if t not in prices.columns:
            continue
        col = lambda f: (ohlcv[f][t] if f in ohlcv and t in ohlcv[f].columns else None)
        ent[t] = entry_check(prices[t], col("High"), col("Low"), col("Volume"))

    fwd = {}
    for t in pool:
        f = fetch_forward(t, price=ent.get(t, {}).get("price"), cache_only=args.offline)
        fs = forward_score(f) if f.get("ok") else {"fwd_score": None, "fwd_reject": None,
                                                   "coverage": "none"}
        fwd[t] = {**fs, "summary": fwd_describe(f) if f.get("ok") else "no analyst coverage"}

    r6 = pd.Series({t: e.get("ret_6m") for t, e in ent.items() if e.get("ret_6m") is not None})
    rs_pct = (r6.rank(pct=True) * 100).to_dict() if len(r6) else {}

    rows = {}
    for t in tickers:
        a, e = fa[t], ent.get(t)
        theme = theme_of.get(t)
        zone = zone_of.get(theme)
        # No statements, too few years, or broken numbers: not judged. That keeps
        # a company out of the pool, but it must never count as "failed", or a
        # data glitch would fire a sell.
        unknown = a["kind"] is None
        blocks, review = [], []
        if zone == "avoid":
            blocks.append("its sector is in the avoid zone")
        f = fwd.get(t) or {}
        if f.get("fwd_reject"):
            blocks.append("analysts: " + f["fwd_reject"])
            review.append("analysts: " + f["fwd_reject"])
        sec_score = float(ss.loc[theme, "score"]) if theme in ss.index else 50.0
        rank = None
        if a["score"] is not None:
            rank = round(0.45 * a["score"] + 0.25 * rs_pct.get(t, 50.0) + 0.15 * sec_score
                         + 0.15 * (f.get("fwd_score") if f.get("fwd_score") is not None else 50.0), 1)
        rows[t] = {"price": (e or {}).get("price"), "in_pool": a["passed"],
                   "fund_reasons": None if unknown else a["reasons"],
                   "entry": e, "blocks": blocks, "review": review, "theme": theme,
                   "zone": zone, "rank": rank, "fwd": f}

    # ---- book
    print("  [4/5] Book")
    book = bookmod.load(market)
    first = book["started"] is None
    actions = bookmod.update(book, as_of, rows, regime["ok"])
    bookmod.save(market, book)

    def base(t):
        a, r = fa[t], rows[t]
        m = a["metrics"]
        return {"ticker": t, "name": a.get("name"), "theme": r["theme"], "zone": r["zone"],
                "quality": a["score"], "rank": r["rank"], "price": r["price"],
                "rev_cagr": m.get("rev_cagr"), "ni_cagr": m.get("ni_cagr"),
                "ret_cap": m.get("roce_avg", m.get("roe_avg")),
                "fwd": r["fwd"].get("summary"), "fwd_score": r["fwd"].get("fwd_score"),
                "coverage": r["fwd"].get("coverage")}

    buy, hold = [], []
    for t, act in actions.items():
        pos = book["open"][t]
        row = {**base(t), "signal_date": pos["date"], "entry": pos["entry"],
               "ret": round(pos["last"] / pos["entry"] - 1, 4), "days": act["days"],
               "stop": pos["stop"], "stop_note": pos.get("stop_note"),
               "setup": pos["setup"], "why": pos["why"], "review": act["review"],
               "note": pos.get("note")}
        if act["action"] == "BUY":
            risk = max(act["risk_for_buyer"], 0.03)
            if act["fresh_today"] and pos["date"] != as_of:
                e = ent.get(t) or {}
                row.update(setup=e.get("setup", row["setup"]), why=e.get("why", row["why"]),
                           again=True)
            row.update(buy_max=act["buy_max"], buy_stop=act["stop_for_buyer"], risk_pct=risk,
                       weight=round(min(CONFIG["risk_per_position"] / risk, CONFIG["max_weight"]), 4),
                       new=(pos["date"] == as_of), fresh_today=act["fresh_today"])
            buy.append(row)
        else:
            row["no_add"] = act["no_add"]
            hold.append(row)
    buy.sort(key=lambda x: -(x["rank"] or 0))
    hold.sort(key=lambda x: x["signal_date"])

    watch, not_ready = [], []
    for t in pool:
        if t in book["open"]:
            continue
        e, r = ent.get(t) or {"state": "not_ready", "why": "no price data"}, rows[t]
        if e["state"] == "not_ready":
            not_ready.append({**base(t), "why": e.get("why")})
            continue
        stops = list(r["blocks"]) + ([] if regime["ok"] else ["the market is weak"])
        if e["state"] == "buy":                      # gate passes, something blocks it
            why = "; ".join(stops) if stops else "sold recently; waiting six weeks"
            watch.append({**base(t), "why": why, "wait_for": "that to clear",
                          "ready": True, "alert": None})
        else:
            watch.append({**base(t), "why": e["why"], "wait_for": e["wait_for"],
                          "alert": e.get("alert"), "alert_dir": e.get("alert_dir"),
                          "blocked": "; ".join(stops) or None})
    watch.sort(key=lambda x: -(x["rank"] or 0))
    not_ready.sort(key=lambda x: -(x["quality"] or 0))

    state_of = {**{t: "watch" for t in pool}, **{x["ticker"]: "not_ready" for x in not_ready},
                **{x["ticker"]: "hold" for x in hold}, **{x["ticker"]: "buy" for x in buy}}
    universe = []
    for t in tickers:
        a = fa[t]
        universe.append({**base(t), "in_pool": a["passed"], "kind": a["kind"],
                         "state": state_of.get(t, "out"), "reasons": a["reasons"],
                         "years": a["years"], "as_of": a["as_of"], "stale": a["stale"],
                         "checks": [[c["name"], fund._fmt(c["value"], c["fmt"]), c["ok"], c["need"]]
                                    for c in a["checks"]]})

    sectors = []
    for name, r in ss.iterrows():
        sectors.append({"theme": name, "rank": int(r["rank"]), "score": r["score"],
                        "zone": r["zone"], "reason": r["reason"],
                        "breadth_50d": r.get("breadth_50d"), "rs_1m": r.get("rs_1m"),
                        "oscillator": r.get("oscillator"), "osc_slope": r.get("osc_slope"),
                        "in_pool": sum(1 for t in pool if theme_of.get(t) == name)})

    if first:
        warnings.append("This is the book's first run. History starts today; there are no "
                        "earlier signals to show yet.")
    now = datetime.now(timezone.utc)
    doc = {
        "market": market, "data_through": as_of,
        "generated_utc": now.strftime("%Y-%m-%d %H:%M UTC"),
        "generated_iso": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "config": CONFIG, "warnings": warnings, "regime": regime,
        "counts": {"universe": len(tickers), "judged": judged, "pool": len(pool),
                   "buy": len(buy), "hold": len(hold), "watch": len(watch),
                   "not_ready": len(not_ready)},
        "buy": buy, "hold": hold, "watch": watch, "not_ready": not_ready,
        "sold": book["closed"], "events": list(reversed(book["events"])),
        "weeks": book["weeks"], "stats": bookmod.stats(book),
        "sectors": sectors, "universe": universe,
    }
    print("  [5/5] Writing site data")
    emit(market, doc)
    return True


def print_headline(markets):
    for m in markets:
        f = ROOT / "docs" / "data" / f"{m}.json"
        if not f.exists():
            continue
        d = json.loads(f.read_text())
        c = d["counts"]
        print(f"\n  {m.upper()}  data through {d['data_through']}  |  market {d['regime']['label']}"
              f"  |  pool {c['pool']} of {c['universe']}")
        sold = [x for x in d["sold"] if x["exit_date"] == d["data_through"]]
        for x in sold:
            print(f"    SELL  {x['ticker']:14s} {x['ret'] * 100:+6.1f}%  {x['reason'][:60]}")
        for x in d["buy"][:12]:
            tag = "NEW " if x.get("new") else "    "
            print(f"    BUY {tag}{x['ticker']:14s} up to {x['buy_max']:>10,.2f}  stop {x['buy_stop']:>10,.2f}"
                  f"  risk {x['risk_pct'] * 100:4.1f}%  weight {x['weight'] * 100:4.1f}%")
        if not d["buy"]:
            print("    BUY   nothing this week")
        print(f"    HOLD  {c['hold']} positions   WATCH {c['watch']} waiting for an entry")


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
    ap = argparse.ArgumentParser(description="Refresh, screen, update the book, publish.")
    ap.add_argument("--market", choices=["india", "us", "both"], default="both")
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--no-serve", action="store_true")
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
            traceback.print_exc(limit=4)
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
