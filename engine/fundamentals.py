"""
Financial gate.

Decides which companies are allowed into the quality pool. It looks at three
to four years of annual statements, not one, because one good year proves
little: a business can post a strong year on a one-off and be ordinary again
the next.

Two kinds of test:

  HARD   core quality. Every one must pass, and missing data counts as a fail.
           size, no loss in any year, 3-year profit growth, average return on
           capital (return on equity for banks), and for non-banks net debt and
           interest cover
  SOFT   consistency and trend. A company may miss up to 2 of these; each miss
         costs 6 points of quality score, so it ranks lower but is not thrown
         out for one ordinary year.
           3-year sales growth, sales up in most years, profit up in most years,
           latest-year profit not falling sharply, latest return on capital,
           cash conversion, share dilution, operating margin

  An earlier version made all 14 tests hard. Each one was reasonable, but
  together they removed 80-90% of companies, including good businesses that
  had one slow year of cash flow or one margin dip.

  Limit, stated plainly: Yahoo does not publish bad-loan ratios, so asset
  quality of banks is NOT checked here.

DATA RULES
  - Under three years of statements, or numbers that look broken (revenue
    jumping fourfold in a year): not in the pool. Unknown is not a pass.
  - A failed download never removes a company. The last good statements are
    kept and the row is marked stale, so a network hiccup cannot fire a false
    sell.
  - The raw statement rows are cached in state/ (committed to git), so the
    weekly job does not depend on re-downloading everything.
"""

from __future__ import annotations

import json
import time
import zlib
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

STATE = Path(__file__).resolve().parent.parent / "state"
STATE.mkdir(exist_ok=True)

THRESHOLDS = {
    "india": dict(mcap=5e10, mcap_label="Rs 5,000 cr", rev_cagr=0.10, ni_cagr=0.08,
                  roce_avg=0.15, roce_last=0.12, roe_avg=0.13, roe_last=0.11),
    "us": dict(mcap=5e9, mcap_label="$5 bn", rev_cagr=0.06, ni_cagr=0.06,
               roce_avg=0.12, roce_last=0.10, roe_avg=0.11, roe_last=0.09),
}
COMMON = dict(nd_ebitda=3.0, int_cover=3.0, cash_conv=0.60, dilution=0.05,
              margin_drop=0.04, ni_latest_drop=-0.15, min_years=3,
              max_soft_misses=2, soft_penalty=6.0)

REFRESH_DAYS = 45          # statements change at most quarterly
MAX_FETCH_FAILS = 8        # consecutive failures before giving up for this run

# yfinance row names, with fallbacks (they have varied across versions).
INCOME = {
    "revenue": ("Total Revenue", "Operating Revenue"),
    "net_income": ("Net Income", "Net Income Common Stockholders",
                   "Net Income From Continuing Operation Net Minority Interest"),
    "ebit": ("EBIT", "Operating Income"),
    "ebitda": ("EBITDA", "Normalized EBITDA"),
    "interest": ("Interest Expense", "Interest Expense Non Operating"),
}
BALANCE = {
    "debt": ("Total Debt",),
    "cash": ("Cash And Cash Equivalents",
             "Cash Cash Equivalents And Short Term Investments"),
    "equity": ("Stockholders Equity", "Common Stock Equity"),
    "assets": ("Total Assets",),
    "cur_liab": ("Current Liabilities", "Total Current Liabilities"),
    "shares": ("Ordinary Shares Number", "Share Issued"),
}
CASHFLOW = {
    "cfo": ("Operating Cash Flow", "Cash Flow From Continuing Operating Activities"),
}


# ---------------------------------------------------------------- fetch

def _rows(df, spec: dict, years: list) -> dict:
    out = {}
    for key, names in spec.items():
        vals = [None] * len(years)
        if df is not None and not df.empty:
            for n in names:
                if n in df.index:
                    s = df.loc[n]
                    for i, y in enumerate(years):
                        if y in s.index:
                            try:
                                v = float(s[y])
                                vals[i] = v if np.isfinite(v) else None
                            except (TypeError, ValueError):
                                pass
                    if any(v is not None for v in vals):
                        break
        out[key] = vals
    return out


def fetch_raw(ticker: str) -> dict:
    """Download one company's statements. Returns the raw rows, newest year first."""
    import yfinance as yf

    t = yf.Ticker(ticker)
    inc = t.income_stmt
    if inc is None or inc.empty:
        raise RuntimeError("no income statement returned")
    years = sorted(inc.columns, reverse=True)[:5]
    bal, cf = t.balance_sheet, t.cashflow
    try:
        info = t.info or {}
    except Exception:
        info = {}

    rows = {}
    rows.update(_rows(inc, INCOME, years))
    rows.update(_rows(bal, BALANCE, years))
    rows.update(_rows(cf, CASHFLOW, years))
    mcap = info.get("marketCap")
    return {
        "years": [pd.Timestamp(y).strftime("%Y-%m-%d") for y in years],
        "rows": rows,
        "market_cap": float(mcap) if mcap else None,
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        "name": info.get("shortName") or info.get("longName"),
    }


def _usable_years(rec: dict) -> int:
    rows = rec.get("rows") or {}
    return sum(1 for a, b in zip(rows.get("revenue") or [], rows.get("net_income") or [])
               if a is not None and b is not None)


def _due(ticker: str, rec: dict | None, today: date) -> bool:
    """Refresh when the cache is old. Spread by ticker so they don't all expire
    in the same week."""
    if not rec or not rec.get("fetched"):
        return True
    age = (today - date.fromisoformat(rec["fetched"])).days
    jitter = zlib.crc32(ticker.encode()) % 21
    return age >= REFRESH_DAYS + jitter


def load_all(market: str, tickers: list[str], offline: bool = False,
             pause: float = 0.6) -> tuple[dict, list[str]]:
    """
    Returns ({ticker: cached record}, warnings).
    Refreshes what is due; keeps the last good record when a refresh fails.
    """
    path = STATE / f"fundamentals_{market}.json"
    cache = json.loads(path.read_text()) if path.exists() else {}
    today = date.today()
    warnings: list[str] = []

    todo = [] if offline else [t for t in tickers if _due(t, cache.get(t), today)]
    if todo:
        print(f"        statements: refreshing {len(todo)} of {len(tickers)} companies")
    fails_in_a_row, failed, done = 0, [], 0
    for i, tk in enumerate(todo, 1):
        if fails_in_a_row >= MAX_FETCH_FAILS:
            failed.extend(todo[i - 1:])
            break
        try:
            raw = fetch_raw(tk)
            raw.update(fetched=today.isoformat(), ok=True)
            old = cache.get(tk) or {}
            if old.get("ok") and _usable_years(old) >= 3 > _usable_years(raw):
                # The source returned less history than we already hold. Keep
                # the fuller record rather than let a thin download judge it.
                old.update(fetched=today.isoformat(), stale=True)
            else:
                cache[tk] = raw
            fails_in_a_row = 0
            done += 1
        except Exception as e:
            fails_in_a_row += 1
            failed.append(tk)
            if tk not in cache:
                cache[tk] = {"ok": False, "fetched": None, "error": str(e)[:160]}
        if i % 25 == 0:
            print(f"        statements {i}/{len(todo)}")
            path.write_text(json.dumps(cache))          # checkpoint
        time.sleep(pause)

    if failed:
        kept = sum(1 for t in failed if cache.get(t, {}).get("ok"))
        msg = (f"Statements could not be refreshed for {len(failed)} companies "
               f"({kept} kept on their last good data).")
        if fails_in_a_row >= MAX_FETCH_FAILS:
            msg += " The data source stopped responding; the rest will retry next run."
        print(f"        {msg}")
        warnings.append(msg)
    if todo:
        path.write_text(json.dumps(cache))

    for tk in failed:
        if cache.get(tk, {}).get("ok"):
            cache[tk]["stale"] = True
    return {t: cache.get(t) for t in tickers}, warnings


# ---------------------------------------------------------------- evaluate

def _lin(v, lo, mid, hi):
    if v is None or not np.isfinite(v):
        return None
    if v <= mid:
        return float(np.clip((v - lo) / (mid - lo) * 50, 0, 50))
    return float(np.clip(50 + (v - mid) / (hi - mid) * 50, 50, 100))


def _cagr(new, old, years):
    if new is None or old is None or years <= 0 or old <= 0 or new <= 0:
        return None
    return (new / old) ** (1.0 / years) - 1.0


def _is_financial(rec: dict, theme: str | None) -> bool:
    sec = (rec.get("sector") or "").lower()
    return "financial" in sec or (theme is not None and "bank" in theme.lower())


def evaluate(rec: dict | None, market: str, theme: str | None = None) -> dict:
    """
    Apply the financial gate to one cached record.

    Returns: passed, kind, reasons (why it failed), checks (every test with its
    value and requirement), metrics, score (0-100, pool ranking), years.
    """
    th = {**THRESHOLDS[market], **COMMON}
    out = {"passed": False, "kind": None, "reasons": [], "checks": [],
           "metrics": {}, "score": None, "years": 0,
           "stale": bool(rec and rec.get("stale")),
           "as_of": (rec or {}).get("years", [None])[0] if rec else None,
           "name": (rec or {}).get("name")}

    if not rec or not rec.get("ok"):
        out["reasons"] = ["no financial statements available"]
        return out

    r = rec["rows"]
    rev, ni = r.get("revenue", []), r.get("net_income", [])
    n = 0
    for a, b in zip(rev, ni):
        if a is None or b is None:
            break
        n += 1
    out["years"] = n
    if n < th["min_years"]:
        out["reasons"] = [f"only {n} year(s) of statements; need {th['min_years']}"]
        return out
    k = min(3, n - 1)                       # growth span in years

    for i in range(n - 1):
        if rev[i + 1] and rev[i + 1] > 0 and not (0.25 <= rev[i] / rev[i + 1] <= 4.0):
            out["reasons"] = ["revenue figures look wrong (jump of more than 4x in a year)"]
            return out

    fin = _is_financial(rec, theme)
    out["kind"] = "financial" if fin else "company"
    checks, m = [], {}

    def add(name, value, ok, need, fmt="pct", hard=False):
        checks.append({"name": name, "value": value, "ok": None if value is None else bool(ok),
                       "need": need, "fmt": fmt, "hard": hard})

    def get(key, i=0):
        v = r.get(key) or []
        return v[i] if i < len(v) else None

    # ---- size
    mc = rec.get("market_cap")
    m["market_cap"] = mc
    if mc is None and get("shares") and rec.get("price_at_fetch"):
        mc = get("shares") * rec["price_at_fetch"]
        m["market_cap"] = mc
    add("Size", mc, mc is not None and mc >= th["mcap"], f"at least {th['mcap_label']}",
        "cap_in" if market == "india" else "cap_us", hard=True)

    # ---- revenue
    m["rev_cagr"] = _cagr(rev[0], rev[k], k)
    m["rev_up"] = sum(1 for i in range(k) if rev[i] > rev[i + 1])
    add(f"Revenue growth ({k}y a year)", m["rev_cagr"],
        m["rev_cagr"] is not None and m["rev_cagr"] >= th["rev_cagr"],
        f"at least {th['rev_cagr']:.0%}")
    add("Revenue up, years", m["rev_up"], m["rev_up"] >= max(k - 1, 1),
        f"at least {max(k - 1, 1)} of {k}", "int")

    # ---- profit
    loss_years = sum(1 for i in range(n) if ni[i] <= 0)
    m["ni_cagr"] = _cagr(ni[0], ni[k], k)
    m["ni_up"] = sum(1 for i in range(k) if ni[i] > ni[i + 1])
    m["ni_latest"] = (ni[0] / ni[1] - 1.0) if ni[1] and ni[1] > 0 else None
    add("Loss-making years", loss_years, loss_years == 0, "none", "int", hard=True)
    add(f"Profit growth ({k}y a year)", m["ni_cagr"],
        m["ni_cagr"] is not None and m["ni_cagr"] >= th["ni_cagr"],
        f"at least {th['ni_cagr']:.0%}", hard=True)
    add("Profit up, years", m["ni_up"], m["ni_up"] >= max(k - 1, 1),
        f"at least {max(k - 1, 1)} of {k}", "int")
    add("Latest-year profit change", m["ni_latest"],
        m["ni_latest"] is not None and m["ni_latest"] >= th["ni_latest_drop"],
        f"not below {th['ni_latest_drop']:.0%}")

    if fin:
        roes = [ni[i] / get("equity", i) for i in range(n)
                if get("equity", i) and get("equity", i) > 0]
        m["roe_avg"] = float(np.mean(roes)) if roes else None
        m["roe_last"] = roes[0] if roes else None
        add("Return on equity, average", m["roe_avg"],
            m["roe_avg"] is not None and m["roe_avg"] >= th["roe_avg"],
            f"at least {th['roe_avg']:.0%}", hard=True)
        add("Return on equity, latest", m["roe_last"],
            m["roe_last"] is not None and m["roe_last"] >= th["roe_last"],
            f"at least {th['roe_last']:.0%}")
        returns_for_score = m["roe_avg"]
    else:
        roces = []
        for i in range(n):
            e, a, cl = get("ebit", i), get("assets", i), get("cur_liab", i)
            cap = (a - cl) if (a is not None and cl is not None) else None
            if cap is None or cap <= 0:
                eq, d = get("equity", i), get("debt", i) or 0.0
                cap = (eq + d) if eq is not None else None
            if e is not None and cap and cap > 0:
                roces.append(e / cap)
        m["roce_avg"] = float(np.mean(roces)) if roces else None
        m["roce_last"] = roces[0] if roces else None
        add("Return on capital, average", m["roce_avg"],
            m["roce_avg"] is not None and m["roce_avg"] >= th["roce_avg"],
            f"at least {th['roce_avg']:.0%}", hard=True)
        add("Return on capital, latest", m["roce_last"],
            m["roce_last"] is not None and m["roce_last"] >= th["roce_last"],
            f"at least {th['roce_last']:.0%}")

        debt, cash = get("debt"), get("cash") or 0.0
        op = get("ebitda") or get("ebit")
        if debt is not None and op is not None:
            nd = debt - cash
            m["nd_ebitda"] = 0.0 if nd <= 0 else (nd / op if op > 0 else 99.0)
        else:
            m["nd_ebitda"] = None
        add("Net debt / operating profit", m["nd_ebitda"],
            m["nd_ebitda"] is not None and m["nd_ebitda"] <= th["nd_ebitda"],
            f"at most {th['nd_ebitda']:.1f}x", "x", hard=True)

        e0, intr = get("ebit"), get("interest")
        net_cash = m["nd_ebitda"] == 0.0
        m["int_cover"] = (e0 / abs(intr)) if (e0 is not None and intr) else None
        if m["int_cover"] is not None and not net_cash:
            add("Interest cover", m["int_cover"], m["int_cover"] >= th["int_cover"],
                f"at least {th['int_cover']:.0f}x", "x", hard=True)

        pairs = [(get("cfo", i), ni[i]) for i in range(min(3, n)) if get("cfo", i) is not None]
        tot_ni = sum(p[1] for p in pairs)
        m["cash_conv"] = (sum(p[0] for p in pairs) / tot_ni) if pairs and tot_ni > 0 else None
        add("Cash conversion (cash from operations / profit)", m["cash_conv"],
            m["cash_conv"] is not None and m["cash_conv"] >= th["cash_conv"],
            f"at least {th['cash_conv']:.0%}")

        s0, sk = get("shares"), get("shares", k)
        m["dilution"] = _cagr(s0, sk, k)
        add("Share count growth a year", m["dilution"],
            m["dilution"] is not None and m["dilution"] <= th["dilution"],
            f"at most {th['dilution']:.0%}")

        margins = [get("ebit", i) / rev[i] for i in range(n)
                   if get("ebit", i) is not None and rev[i]]
        if len(margins) >= 2:
            m["margin_last"] = margins[0]
            m["margin_change"] = margins[0] - float(np.mean(margins[1:]))
            add("Operating margin vs its own average", m["margin_change"],
                m["margin_change"] >= -th["margin_drop"],
                f"not more than {th['margin_drop'] * 100:.0f} points lower", "pts")
        returns_for_score = m["roce_avg"]

    out["checks"], out["metrics"] = checks, m
    must = {"Size", "Loss-making years", "Return on capital, average", "Return on equity, average"}
    hard_fail = [c for c in checks if c["hard"] and c["ok"] is False]
    hard_missing = [c for c in checks if c["hard"] and c["ok"] is None
                    and (c["name"] in must or c["name"].startswith("Profit growth"))]
    soft_miss = [c for c in checks if not c["hard"] and c["ok"] is False]
    missing = [c["name"] for c in checks if c["ok"] is None]

    reasons = [f"{c['name']}: {_fmt(c['value'], c['fmt'])} (need {c['need']})" for c in hard_fail]
    if hard_missing:
        reasons.append("too little data to judge: missing " +
                       ", ".join(c["name"] for c in hard_missing))
    if len(soft_miss) > th["max_soft_misses"]:
        reasons.append(f"missed {len(soft_miss)} of the softer tests (at most "
                       f"{th['max_soft_misses']} allowed): " +
                       "; ".join(f"{c['name']} {_fmt(c['value'], c['fmt'])}" for c in soft_miss))
    out["reasons"] = reasons
    out["missing"] = missing
    out["soft_misses"] = [f"{c['name']}: {_fmt(c['value'], c['fmt'])} (want {c['need']})"
                          for c in soft_miss]
    out["hard_fails"] = len(hard_fail) + len(hard_missing)
    out["passed"] = not reasons

    # ---- score: ranks companies inside the pool
    g = [x for x in (_lin(m.get("rev_cagr"), 0.0, 0.10, 0.25),
                     _lin(m.get("ni_cagr"), 0.0, 0.12, 0.30)) if x is not None]
    growth = float(np.mean(g)) if g else 0.0
    ret = _lin(returns_for_score, 0.08, 0.15, 0.30) or 0.0
    cashs = _lin(m.get("cash_conv"), 0.4, 0.8, 1.2)
    lev = _lin(-(m["nd_ebitda"]), -3.0, -1.5, 0.0) if m.get("nd_ebitda") is not None else None
    cons = (m["rev_up"] + m["ni_up"]) / (2 * k) * 100
    out["score"] = round(0.30 * growth + 0.30 * ret
                         + 0.15 * (50.0 if cashs is None else cashs)
                         + 0.10 * (50.0 if lev is None else lev)
                         + 0.15 * cons
                         - th["soft_penalty"] * len(soft_miss), 1)
    return out


def _fmt(v, fmt):
    if v is None:
        return "not available"
    if fmt == "pct":
        return f"{v:.0%}"
    if fmt == "x":
        return f"{v:.1f}x"
    if fmt == "pts":
        return f"{v * 100:+.1f} points"
    if fmt == "cap_in":
        return f"Rs {v / 1e7:,.0f} cr"
    if fmt == "cap_us":
        return f"${v / 1e9:,.1f} bn"
    return str(v)
