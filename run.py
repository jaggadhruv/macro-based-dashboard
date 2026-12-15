#!/usr/bin/env python3
"""
One command. Run this and nothing else.

    python run.py

It decides whether prices need refreshing, processes both markets, writes both
pages, starts a local server and opens your browser.

    python run.py --fresh        force a re-download even if the cache looks current
    python run.py --offline      never download; fail if there is no cache
    python run.py --market india just one market
    python run.py --no-serve     produce files only, do not open a browser
    python run.py --no-gate      skip the fundamental screen (faster)

Prices: every run (unless --offline) downloads the latest prices. Companies
already saved get the last couple of weeks only; new ones get full history.
So a report is always built on the newest close the source has.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from engine.cycle import run_theme, rank_members, build_basket
from engine.gate import apply_gate
from engine.signals import name_state, group_state
from engine.technical import scan as technical_scan
from engine.quality import evaluate as quality_evaluate, trend_health, early_trend
from engine.forward import fetch_forward
from fetch.prices import update_cache, load_ohlcv, coverage_report, DATA
from engine.prepare import clean_calendar, fill_gaps, latest_day_note
from report.dashboard import build_dashboard
from report.snapshot import emit_snapshot
from themes import INDIA_THEMES, US_THEMES, all_tickers

ROOT = Path(__file__).resolve().parent
LEDGER = ROOT / "ledger"
LEDGER.mkdir(exist_ok=True)

# Shown on the page next to the update time, so you can tell which code made a
# snapshot. Change it whenever the code changes.
CODE_VERSION = "2026-12-15c"

BENCHMARK = {"india": "^NSEI", "us": "SPY"}

CONFIG = {
    "entry_zone": 25.0,
    "exit_zone": 75.0,
    "confirm_days": 3,
    "ma_window": 200,
    "smooth": 10,
    "percentile_window": 750,
    "n_tier1": 4,
    "n_tier2": 4,
    "tier1_weight": 0.70,
    "stop_loss": 0.20,
    "max_hold_days": 252,
    "fresh_cycle_weeks": 8,            # a cycle is a BUY only this soon after it starts
    "exit_recent_weeks": 4,            # a cycle that ended this recently says EXIT
    "picks_per_sector": 5,
    "gate_pool": 20,
    "require_forward_coverage": False, # True = only names with analyst coverage
    "stale_after_days": 4,
    # How often the published site is expected to refresh. The page uses this
    # to decide when data is stale, so a weekly site isn't flagged red every
    # weekend. Keep it in step with the cron line in .github/workflows/update.yml.
    "refresh_every_days": 7,
}


# ---------------------------------------------------------------- refresh logic

def needs_refresh(market: str, tickers: list[str]) -> tuple[bool, str]:
    """Always refresh (incrementally): a run should use the newest close the
    source has. Returns the reason, for the log."""
    path = DATA / f"{market}_close.parquet"
    if not path.exists():
        return True, "no saved prices yet: downloading full history"
    try:
        cols = set(pd.read_parquet(path).columns)
    except Exception as e:
        return True, f"saved prices unreadable ({e}): downloading again"
    missing = [t for t in tickers if t not in cols]
    if missing:
        return True, (f"{len(missing)} companies have no saved prices yet "
                      f"(e.g. {', '.join(missing[:4])}); fetching them in full")
    return True, "fetching the latest prices"


# ---------------------------------------------------------------- one market

def process_market(market: str, args) -> dict | None:
    themes = INDIA_THEMES if market == "india" else US_THEMES
    tickers = all_tickers(themes)
    bench = BENCHMARK[market]

    print(f"\n{'=' * 62}\n{market.upper()}  |  {len(themes)} themes, {len(tickers)} tickers\n{'=' * 62}")

    # ---- 1. prices
    refresh, why = needs_refresh(market, tickers + [bench])
    if args.fresh:
        refresh, why = True, "--fresh requested: downloading everything again"
    if args.offline:
        if not (DATA / f"{market}_close.parquet").exists():
            print(f"  [1/8] offline mode and no saved prices -- cannot continue for {market}")
            print(f"::error::{market.upper()}: no saved prices to run offline")
            return None
        refresh, why = False, "offline mode: using saved prices"

    if refresh:
        print(f"  [1/8] Prices: {why}")
        try:
            ohlcv = update_cache(market, tickers + [bench], start=args.start,
                                 incremental=not args.fresh)
        except Exception as e:
            print(f"        download failed: {e}")
            try:
                ohlcv = load_ohlcv(market)
                print("        falling back to the existing cache")
            except FileNotFoundError:
                print(f"        no cache to fall back on -- skipping {market}")
                return None
    else:
        print(f"  [1/8] Using cache: {why}")
        try:
            ohlcv = load_ohlcv(market)
        except FileNotFoundError:
            print(f"        no cache found -- skipping {market}")
            return None

    if args.as_of:                                  # testing aid: replay an earlier date
        ohlcv = {k: v.loc[:args.as_of] for k, v in ohlcv.items()}
    warnings_out = []
    # Clean the prices once, before anything is measured (see engine/prepare.py).
    ohlcv, odd = clean_calendar(ohlcv, tickers)
    if odd:
        recent = [d for d in odd if d >= ohlcv["Close"].index[-1] - pd.Timedelta(days=400)]
        if recent:
            warnings_out.append(f"Ignored {len(recent)} date(s) with prices for almost no "
                                "stocks (index-only sessions): "
                                + ", ".join(d.strftime("%Y-%m-%d") for d in recent[-5:]))
    note = latest_day_note(ohlcv["Close"], tickers)
    if note:
        warnings_out.append(note)
    raw_close = ohlcv["Close"]                     # before gap-filling, for the coverage check
    ohlcv = fill_gaps(ohlcv)
    prices = ohlcv["Close"]
    benchmark = prices[bench].dropna() if bench in prices.columns else None
    if benchmark is None:
        print(f"        WARNING: benchmark {bench} missing; relative strength unavailable")

    cov = coverage_report(raw_close[[t for t in tickers if t in raw_close.columns]])
    bad = cov[~cov["usable"]]
    if len(bad):
        msg = f"{len(bad)} tickers lack history: " + ", ".join(bad['ticker'].tolist()[:8])
        print(f"        {msg}")
        warnings_out.append(msg)
    stale = cov[(cov["stale_days"].fillna(0) > 10) & cov["usable"]]
    if len(stale):
        msg = (f"{len(stale)} tickers have no prices for over 10 days (renamed, merged or "
               f"delisted? fix them in themes.py): " + ", ".join(stale['ticker'].tolist()))
        print(f"        {msg}")
        warnings_out.append(msg)

    # ---- 2. cycle engine
    print("  [2/8] Cycle engine")
    results = {}
    for name, members in themes.items():
        cols = [t for t in members if t in prices.columns]
        px = prices[cols].dropna(how="all")
        px = px.loc[:, px.notna().sum() >= 500]
        if px.shape[1] < 8:
            print(f"        {name:24s} skipped ({px.shape[1]} usable names)")
            continue
        res = run_theme(
            px, name,
            osc_kwargs={k: CONFIG[k] for k in ("ma_window", "smooth", "percentile_window")},
            signal_kwargs={k: CONFIG[k] for k in ("entry_zone", "exit_zone", "confirm_days")},
            basket_kwargs={k: CONFIG[k] for k in ("n_tier1", "n_tier2", "tier1_weight")},
            stop_loss=CONFIG["stop_loss"], max_hold_days=CONFIG["max_hold_days"],
        )
        o = res["oscillator"].dropna()
        live = bool(res["cycles"]) and res["cycles"][-1]["exit_reason"] == "open"
        print(f"        {name:24s} osc={o.iloc[-1]:5.1f}  {px.shape[1]:3d} names  "
              f"{'IN CYCLE' if live else ''}")
        results[name] = {"res": res, "px": px, "live": live}

    if not results:
        print("        no usable themes -- check your ticker list")
        return None

    # ---- 3. rank + gate
    print("  [3/8] Ranking and screening")
    payload = {}
    for name, blob in results.items():
        res, px = blob["res"], blob["px"]
        basket, gate_df = None, None
        if blob["live"]:
            entry = res["cycles"][-1]["entry_date"]
            ranked = rank_members(px, entry)
            if args.no_gate:
                basket = build_basket(ranked, n_tier1=CONFIG["n_tier1"],
                                      n_tier2=CONFIG["n_tier2"],
                                      tier1_weight=CONFIG["tier1_weight"])
            else:
                pool = ranked.head(CONFIG["gate_pool"]).index.tolist()
                th = {"min_roce": 0.10, "min_market_cap": 2e9} if market == "us" else {}
                gate_df = apply_gate(pool, thresholds=th, verbose=False)
                n_ok = int(gate_df["passed"].sum())
                print(f"        {name:24s} gate {n_ok}/{len(pool)} passed")
                basket = build_basket(ranked, eligible=set(gate_df[gate_df["passed"]].index),
                                      n_tier1=CONFIG["n_tier1"], n_tier2=CONFIG["n_tier2"],
                                      tier1_weight=CONFIG["tier1_weight"])
        payload[name] = {"result": res, "basket": basket, "gate": gate_df}

    # ---- 4. technical state
    print("  [4/8] Technical state")
    nstates, gstates = {}, {}
    for name, blob in results.items():
        cols = list(blob["px"].columns)
        sub = lambda f: (ohlcv[f].reindex(columns=cols) if f in ohlcv else None)
        try:
            nstates[name] = name_state(blob["px"], high=sub("High"), low=sub("Low"),
                                       volume=sub("Volume"), benchmark=benchmark)
        except ValueError as e:
            print(f"        {name}: {e}")
            continue
        gstates[name] = group_state(blob["px"], cols, benchmark=benchmark)

    # ---- 4b. technical setups across every ticker in every theme
    print("  [5/8] Technical setups")
    theme_map, rs_map = {}, {}
    for name, ns in nstates.items():
        for tk in ns.index:
            theme_map.setdefault(tk, name)
            v = ns.loc[tk].get("rs_1m")
            if v is not None and not pd.isna(v):
                rs_map[tk] = float(v)
    tech = technical_scan(
        prices, sorted(theme_map.keys()),
        high=ohlcv.get("High"), low=ohlcv.get("Low"), volume=ohlcv.get("Volume"),
        rs_map=rs_map, theme_map=theme_map,
    )
    if len(tech):
        counts = tech["signal"].value_counts().to_dict()
        print(f"        {len(tech)} setups from {len(theme_map)} names: {counts}")
    else:
        print(f"        no setups met the quality floor today")

    # ---- 5b. quality screen. EVERY member of every sector is checked, so a
    # company with strong fundamentals is never missed just because its recent
    # price move is middling. Three tests, all required (engine/quality.py):
    # the trend is not falling, the latest results are good, analysts are not
    # cutting. "Not checked" is never treated as a pass.
    print("  [6/8] Quality screen (every sector member)")
    pool = sorted(theme_map.keys())
    trend_ok = {tk for tk in pool if tk in prices.columns and trend_health(prices[tk])["ok"]}
    early_ok = {tk for tk in pool if tk in prices.columns and tk not in trend_ok
                and early_trend(prices[tk])["ok"]}
    print(f"        {len(trend_ok)} of {len(pool)} names are not falling")

    fund_df = forward_map = None
    if not args.no_gate:
        th = {"min_roce": 0.10, "min_market_cap": 2e9} if market == "us" else {}
        fund_df = apply_gate(pool, thresholds=th, verbose=False)
        n_fund = int(fund_df["passed"].sum())
        n_nodata = int((fund_df["reasons"] == "no_data").sum())
        n_stale = int(fund_df.get("stale", pd.Series(dtype=bool)).fillna(False).sum())
        print(f"        latest results: {n_fund}/{len(fund_df)} pass "
              f"({n_nodata} without data, {n_stale} on last good data)")
        if n_nodata > len(pool) * 0.3:
            warnings_out.append(f"Financial results missing for {n_nodata} of {len(pool)} companies "
                                "(the source did not answer); they retry next run.")
        # Analyst estimates only for the names still in contention.
        cands = [tk for tk in pool if (tk in trend_ok or tk in early_ok) and tk in fund_df.index
                 and bool(fund_df.loc[tk, "passed"])]
        forward_map = {}
        for i, tk in enumerate(cands, 1):
            px = float(prices[tk].dropna().iloc[-1]) if tk in prices.columns else None
            try:
                forward_map[tk] = fetch_forward(tk, price=px)
            except Exception as e:
                forward_map[tk] = {"ok": False, "error": str(e)[:120]}
            if i % 25 == 0:
                print(f"        analyst estimates {i}/{len(cands)}")
        covered = sum(1 for f in forward_map.values() if f.get("n_analysts"))
        print(f"        analyst coverage on {covered}/{len(cands)} candidates")
    else:
        print("        --no-gate: screening on price structure only "
              "(no fundamentals, no forward estimates)")

    quality = quality_evaluate(
        pool, prices, fundamentals=fund_df, forward=forward_map,
        require_forward_coverage=CONFIG["require_forward_coverage"])
    if len(quality) and fund_df is not None:
        # Fundamental quality score, 0-100, among the names that passed: higher
        # return on capital and faster growth on the latest results rank higher.
        ok = quality[quality["quality_passed"] | quality["early_eligible"]].index
        f = fund_df.reindex(ok)
        parts = [(f.get("roce"), 0.4), (f.get("revenue_growth"), 0.3), (f.get("profit_growth"), 0.3)]
        score = pd.Series(0.0, index=ok)
        used = 0.0
        for col, w in parts:
            if col is not None and col.notna().sum() >= 2:
                score += col.rank(pct=True).fillna(0.5) * w
                used += w
        quality["fund_score"] = (score / used * 100).round(1) if used else None
        for col in ("growth_basis", "results_period", "profit_growth", "name", "industry"):
            if col in fund_df.columns:
                quality[col] = fund_df[col].reindex(quality.index)
    n_pass = int(quality["quality_passed"].sum()) if len(quality) else 0
    print(f"        {n_pass}/{len(pool)} pass every quality check")

    if len(tech) and len(quality):
        before = len(tech)
        keep = [tk for tk in tech.index
                if tk in quality.index and bool(quality.loc[tk, "quality_passed"])]
        tech = tech.loc[keep]
        for col in ("fwd_score", "fwd_summary", "coverage", "drawdown_from_high"):
            if col in quality.columns:
                tech[col] = [quality.loc[tk, col] for tk in tech.index]
        print(f"        technical setups: {len(tech)} of {before} survive the quality gate")

    # ---- 5. ledger
    print("  [7/8] Ledger")
    stamp = datetime.now().strftime("%Y-%m-%d")
    rec = {"date": stamp, "market": market, "config": CONFIG, "themes": {}}
    for name, blob in payload.items():
        b = blob["basket"]
        rec["themes"][name] = {
            "oscillator": float(blob["result"]["oscillator"].dropna().iloc[-1]),
            "in_cycle": b is not None and not b.empty,
            "basket": ([{"ticker": t, "rank": int(r["basket_rank"]), "tier": r["tier"],
                         "weight": round(float(r["weight"]), 4)}
                        for t, r in b.iterrows()] if b is not None and not b.empty else []),
        }
    rec["technical"] = ([{"ticker": tk, "signal": r["signal"], "quality": r["quality"],
                          "entry": r["entry"], "stop": r["stop"], "target": r["target"],
                          "reward_risk": r["reward_risk"]}
                         for tk, r in tech.iterrows()] if len(tech) else [])
    (LEDGER / f"{stamp}-{market}.json").write_text(json.dumps(rec, indent=1, default=str))

    # ---- 6. outputs
    print("  [8/8] Writing pages")
    build_dashboard(payload, filename=f"dashboard-{market}-{stamp}.html",
                    entry_zone=CONFIG["entry_zone"], exit_zone=CONFIG["exit_zone"])
    emit_snapshot(market, payload, nstates, gstates, CONFIG,
                  data_through=prices.index[-1], coverage_warnings=warnings_out,
                  technical=tech, quality=quality,
                  quality_mode="price structure only" if args.no_gate
                  else "trend + latest-quarter fundamentals + analyst estimates",
                  code_version=CODE_VERSION)
    return {"market": market, "themes": len(payload)}


# ---------------------------------------------------------------- summary

def print_headline(markets: list[str]) -> None:
    """Show the answer in the terminal too, so you see it before the browser opens."""
    for m in markets:
        f = ROOT / "docs" / "data" / f"{m}.json"
        if not f.exists():
            continue
        d = json.loads(f.read_text())
        print(f"\n  {m.upper()}  (data through {d['data_through']})")
        rng = d.get("buy_range", [])
        print("    BUYING RANGE: " + (", ".join(f"{r['theme']} ({r['score']:.0f})" for r in rng) or "none"))
        for i, bet in enumerate(d.get("bets", []), 1):
            print(f"    BET {i}: {bet['theme']}  -- {bet['why']}")
            for st in bet.get("stocks", []):
                print(f"              {st['ticker']:16s} buy up to {st['buy_up_to'] or 0:10,.2f}  "
                      f"stop {st['stop'] or 0:10,.2f}")
        acts = d.get("actions", [])
        print("    THIS WEEK" + ("" if acts else ": nothing to do; no sector has a fresh signal"))
        for a in acts:
            print(f"    {a['status']:9s} {a['theme']:24s} {a['text']}")
            for st in a.get("stocks", []):
                print(f"              {st['ticker']:16s} buy up to {st['buy_up_to'] or 0:10,.2f}  "
                      f"stop {st['stop'] or 0:10,.2f} ({st['stop_basis']})")
            if a.get("names"):
                print(f"              {', '.join(a['names'])}")

        for zone, label in (("leading", "LEADING"), ("building", "BUILDING"), ("avoid", "AVOID")):
            names = d.get("zones", {}).get(zone, [])
            if names:
                print(f"    {label:9s} {', '.join(names)}")

        picks = d.get("picks", [])
        if picks:
            print("    TOP PICKS")
            for p in picks:
                tech = f"  [{p['tech_signal']} {p['tech_rr']:.1f}R]" if p.get("tech_signal") else ""
                print(f"      {p['pick_rank']}. {p['ticker']:16s} {p['theme'][:20]:20s} "
                      f"score {p['pick_score']:5.1f}  {p.get('setup', '')}{tech}")

        tech = d.get("technical", [])
        if tech:
            print(f"    TECHNICAL SETUPS ({len(tech)} total, best 5)")
            for s in tech[:5]:
                print(f"      {s['ticker']:16s} {s['signal']:9s} q{s['quality']:5.1f}  "
                      f"entry {s['entry']:9.2f}  stop {s['stop']:9.2f}  "
                      f"target {s['target']:9.2f}  risk {s['risk_pct'] * 100:4.1f}%  "
                      f"{s['reward_risk']:.1f}R")


def serve(port: int, open_browser: bool) -> None:
    import http.server
    import socketserver
    from functools import partial

    docs = ROOT / "docs"

    class H(http.server.SimpleHTTPRequestHandler):
        def end_headers(self):
            self.send_header("Cache-Control", "no-store, max-age=0")
            super().end_headers()

        def log_message(self, *a):
            pass

    for p in range(port, port + 10):
        try:
            with socketserver.TCPServer(("127.0.0.1", p), partial(H, directory=str(docs))) as s:
                url = f"http://localhost:{p}"
                print(f"\n  Dashboard: {url}")
                print("  Ctrl+C to stop.\n")
                if open_browser:
                    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
                s.serve_forever()
            return
        except OSError:
            continue
        except KeyboardInterrupt:
            print("\nStopped.")
            return
    print(f"  No free port between {port} and {port + 9}.")


def main() -> None:
    ap = argparse.ArgumentParser(description="Run the whole pipeline and open the dashboard.")
    ap.add_argument("--market", choices=["india", "us", "both"], default="both")
    ap.add_argument("--fresh", action="store_true", help="force re-download")
    ap.add_argument("--offline", action="store_true", help="never download")
    ap.add_argument("--no-gate", action="store_true", help="skip the fundamental screen")
    ap.add_argument("--no-serve", action="store_true", help="write files only")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--max-age", type=int, default=None, metavar="DAYS",
                    help="kept for compatibility; every run now fetches the latest prices")
    ap.add_argument("--as-of", default=None, help=argparse.SUPPRESS)
    args = ap.parse_args()

    markets = ["india", "us"] if args.market == "both" else [args.market]
    t0 = time.time()
    done = []
    for m in markets:
        try:
            if process_market(m, args):
                done.append(m)
        except Exception as e:
            import traceback
            print(f"\n  {m.upper()} failed: {type(e).__name__}: {e}")
            traceback.print_exc(limit=5)
            here = [fr for fr in traceback.extract_tb(e.__traceback__) if str(ROOT) in fr.filename]
            where = (f" at {Path(here[-1].filename).relative_to(ROOT)} line {here[-1].lineno}"
                     f" ({here[-1].line})") if here else ""
            print(f"::error::{m.upper()} crashed: {type(e).__name__}: {str(e)[:300]}{where}")

    if not done:
        print("\nNothing was produced. Check the messages above.")
        sys.exit(1)

    print(f"\n{'=' * 62}\nDone in {time.time() - t0:.0f}s — {', '.join(m.upper() for m in done)}")
    print_headline(done)
    print("\n  This is a screen for your own research, not advice.")

    if not args.no_serve:
        serve(args.port, open_browser=True)
    else:
        print(f"\n  Files written. View with: python run.py --offline\n")


if __name__ == "__main__":
    main()
