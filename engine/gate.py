"""
Fundamental quality gate.

This is the piece the source system does not have. Its published results include
names that fell 50-60% inside a single cycle. Momentum ranking alone will happily
hand you a leveraged company whose revenue is shrinking.

The gate is BINARY and runs BEFORE basket selection. It does not re-rank; it
removes. Failures are pushed down the list and the next eligible name is promoted.

Growth is judged on the latest quarters where available (last 4 quarters vs
the 4 before, else latest quarter vs a year earlier, else the last year).

Phase 1 uses yfinance financials because they are free and immediate. They are
also less reliable than XBRL. Phase 2 replaces this module with deterministic
XBRL parsing (SEC companyfacts for US, BSE Reg-33 filings for India) with no
change to the interface below.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

CACHE = Path(__file__).resolve().parent.parent / "data" / "fundamentals"
CACHE.mkdir(parents=True, exist_ok=True)

THRESHOLDS = {
    "min_revenue_growth": 0.0,     # TTM revenue YoY must be positive
    "min_profit_growth": 0.0,      # TTM net income YoY must be positive
    "max_net_debt_ebitda": 3.0,
    "min_interest_cover": 3.0,
    "min_roce": 0.12,              # 0.10 for US
    "max_share_growth": 0.05,
    "min_market_cap": 2000e7,      # Rs 2,000 cr; override per market
}


def _safe(d, *keys):
    for k in keys:
        try:
            v = d.get(k)
            if v is not None and not (isinstance(v, float) and np.isnan(v)):
                return float(v)
        except Exception:
            continue
    return None


REFRESH_DAYS = 6           # re-checked every weekly run, so new quarterly results show within a week
MAX_FAILS_IN_A_ROW = 8     # the source has stopped answering: stop asking this run
_fails = {"n": 0}


def _series(df, *names) -> pd.Series | None:
    """One statement row, newest period first, with empty periods dropped."""
    if df is None or getattr(df, "empty", True):
        return None
    for n in names:
        if n in df.index:
            s = df.loc[n]
            try:
                s = s.sort_index(ascending=False)
            except Exception:
                pass
            s = pd.to_numeric(s, errors="coerce").dropna()
            if len(s):
                return s
    return None


def _growth(now, before):
    if now is None or before is None or before == 0:
        return None
    return float((now - before) / abs(before))


def latest_growth(quarterly: pd.Series | None, annual: pd.Series | None) -> tuple:
    """
    Growth on the most recent figures available, best basis first:
      1. the last 4 quarters against the 4 before them (needs 8 quarters)
      2. the latest quarter against the same quarter a year earlier (needs 5)
      3. the last financial year against the one before
    Returns (growth, basis text, end date of the latest period used).
    """
    if quarterly is not None and len(quarterly) >= 8:
        q = quarterly.iloc[:8]
        return (_growth(float(q.iloc[:4].sum()), float(q.iloc[4:8].sum())),
                "last 4 quarters vs the 4 before", q.index[0])
    if quarterly is not None and len(quarterly) >= 5:
        return (_growth(float(quarterly.iloc[0]), float(quarterly.iloc[4])),
                "latest quarter vs a year earlier", quarterly.index[0])
    if annual is not None and len(annual) >= 2:
        return (_growth(float(annual.iloc[0]), float(annual.iloc[1])),
                "last financial year", annual.index[0])
    return None, None, None


def _ttm(quarterly: pd.Series | None, annual: pd.Series | None) -> float | None:
    """Last four quarters summed, else the latest annual figure."""
    if quarterly is not None and len(quarterly) >= 4:
        return float(quarterly.iloc[:4].sum())
    if annual is not None and len(annual):
        return float(annual.iloc[0])
    return None


def _date(d) -> str | None:
    try:
        return pd.Timestamp(d).strftime("%Y-%m-%d")
    except Exception:
        return None


def fetch_fundamentals(ticker: str, refresh_days: int = REFRESH_DAYS) -> dict:
    """
    One company's fundamentals on its most recent results, cached on disk.

    Growth is measured on the latest quarters where the source has them (see
    latest_growth), so a company whose last two quarters turned down is caught
    months before its annual report shows it. Re-checked on every weekly run, so a
    company that reports this week is judged on it by the next run. If a refresh fails, the
    last good record is kept (marked stale) rather than replaced by nothing.
    """
    path = CACHE / f"{ticker.replace('.', '_')}.json"
    old = None
    if path.exists():
        try:
            old = json.loads(path.read_text())
        except Exception:
            old = None
        age = (time.time() - path.stat().st_mtime) / 86400
        due = refresh_days
        if old is not None and age < due and "growth_basis" in old and "industry" in old:
            return old
    if _fails["n"] >= MAX_FAILS_IN_A_ROW:
        if old and old.get("ok"):
            return {**old, "stale": True}
        return {"ticker": ticker, "ok": False, "error": "source not answering; retry next run"}

    import yfinance as yf

    rec = {"ticker": ticker, "fetched": time.strftime("%Y-%m-%d"), "ok": False}
    try:
        t = yf.Ticker(ticker)
        try:
            info = t.info or {}
        except Exception:
            info = {}
        fin, qfin = t.financials, t.quarterly_financials
        qbs = t.quarterly_balance_sheet
        bs = qbs if qbs is not None and not qbs.empty else t.balance_sheet

        rec["market_cap"] = _safe(info, "marketCap")
        rec["sector"] = info.get("sector")
        rec["industry"] = info.get("industry")
        rec["name"] = info.get("shortName") or info.get("longName")

        rev_q, rev_a = _series(qfin, "Total Revenue", "TotalRevenue"), _series(fin, "Total Revenue", "TotalRevenue")
        ni_names = ("Net Income", "NetIncome", "Net Income Common Stockholders")
        ni_q, ni_a = _series(qfin, *ni_names), _series(fin, *ni_names)
        ebit_names = ("EBIT", "Operating Income", "OperatingIncome")
        ebit_q, ebit_a = _series(qfin, *ebit_names), _series(fin, *ebit_names)
        int_q, int_a = (_series(qfin, "Interest Expense", "InterestExpense"),
                        _series(fin, "Interest Expense", "InterestExpense"))

        rg, basis, end = latest_growth(rev_q, rev_a)
        pg, pbasis, _ = latest_growth(ni_q, ni_a)
        rec["revenue_growth"], rec["growth_basis"], rec["results_period"] = rg, basis, _date(end)
        rec["profit_growth"], rec["profit_basis"] = pg, pbasis
        rec["revenue"] = _ttm(rev_q, rev_a)
        rec["net_income"] = _ttm(ni_q, ni_a)

        ebit = _ttm(ebit_q, ebit_a)
        interest = _ttm(int_q, int_a)
        if ebit is not None:
            rec["ebit"] = ebit
            if interest is not None and abs(interest) > 0:
                rec["interest_cover"] = float(ebit / abs(interest))

        debt = _series(bs, "Total Debt", "TotalDebt")
        cash = _series(bs, "Cash And Cash Equivalents", "CashAndCashEquivalents")
        equity = _series(bs, "Stockholders Equity", "StockholdersEquity", "Total Stockholder Equity")
        if debt is not None:
            nd = float(debt.iloc[0]) - (float(cash.iloc[0]) if cash is not None else 0.0)
            rec["net_debt"] = nd
            if rec.get("ebit"):
                rec["net_debt_ebit"] = nd / rec["ebit"] if rec["ebit"] > 0 else 99.0
        if equity is not None and rec.get("ebit"):
            cap = float(equity.iloc[0]) + max(rec.get("net_debt", 0.0), 0.0)
            if cap > 0:
                rec["roce"] = rec["ebit"] / cap

        rec["ok"] = rec.get("revenue_growth") is not None
    except Exception as e:
        rec["error"] = str(e)[:200]

    if not rec["ok"]:
        _fails["n"] += 1
        if old and old.get("ok"):
            return {**old, "stale": True}      # keep the last good record; retry next run
    else:
        _fails["n"] = 0
    path.write_text(json.dumps(rec, indent=1))
    return rec


def apply_gate(
    tickers: list[str],
    thresholds: dict | None = None,
    verbose: bool = True,
) -> pd.DataFrame:
    """
    Returns a DataFrame with one row per ticker, a boolean `passed`, and a
    `reasons` string listing every failed check.

    Tickers whose data could not be parsed get passed=False and reason
    'no_data' -- they go to a review queue, never silently into the basket.
    """
    th = {**THRESHOLDS, **(thresholds or {})}
    rows = []
    _fails["n"] = 0

    for i, tk in enumerate(tickers, 1):
        if verbose and i % 25 == 0:
            print(f"  gate {i}/{len(tickers)}")
        f = fetch_fundamentals(tk)
        reasons = []

        if not f.get("ok"):
            rows.append({**f, "ticker": tk, "passed": False, "reasons": "no_data"})
            continue

        rg = f.get("revenue_growth")
        if rg is None or rg <= th["min_revenue_growth"]:
            reasons.append("sales not growing" if rg is None else f"sales {rg:+.0%} ({f.get('growth_basis')})")

        pg = f.get("profit_growth")
        if pg is None or pg <= th["min_profit_growth"]:
            reasons.append("profit not growing" if pg is None else f"profit {pg:+.0%} ({f.get('profit_basis') or f.get('growth_basis')})")

        nd = f.get("net_debt_ebit")
        if nd is not None and nd > th["max_net_debt_ebitda"]:
            reasons.append(f"net debt {nd:.1f}x operating profit")

        ic = f.get("interest_cover")
        if ic is not None and ic < th["min_interest_cover"]:
            reasons.append(f"interest covered only {ic:.1f}x")

        rc = f.get("roce")
        if rc is not None and rc < th["min_roce"]:
            reasons.append(f"return on capital {rc:.0%}")

        mc = f.get("market_cap")
        if mc is not None and mc < th["min_market_cap"]:
            reasons.append("too small")

        rows.append({
            "ticker": tk,
            "passed": len(reasons) == 0,
            "reasons": "; ".join(reasons) if reasons else "",
            "revenue_growth": rg,
            "profit_growth": pg,
            "roce": rc,
            "net_debt_ebit": nd,
            "interest_cover": ic,
            "market_cap": mc,
            "sector": f.get("sector"),
            "industry": f.get("industry"),
            "name": f.get("name"),
            "growth_basis": f.get("growth_basis"),
            "results_period": f.get("results_period"),
            "stale": bool(f.get("stale")),
        })

    df = pd.DataFrame(rows).set_index("ticker")
    if verbose:
        n_pass = int(df["passed"].sum())
        n_nodata = int((df["reasons"] == "no_data").sum())
        print(f"  gate: {n_pass}/{len(df)} passed, {n_nodata} missing data (review queue)")
    return df
