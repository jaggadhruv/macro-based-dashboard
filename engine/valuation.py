"""
Valuation: is the current price reasonable for what the company delivers?

Two measures, both computed from today's price, not from a stale snapshot:

  P/E   today's price / earnings per share from the latest annual statement
  PEG   P/E divided by the company's earnings growth rate (in %). A P/E of 30
        for 30% growth (PEG 1.0) is cheaper, in this sense, than a P/E of 20
        for 5% growth (PEG 4.0).

  relative P/E   P/E against the median P/E of its own sector. IT and
        consumer names always trade higher than banks or metals, so a P/E is
        only "high" compared with its peers.

Value score, 0-100 (higher = cheaper for what you get):
  60% from PEG          3.0 -> 0,   1.5 -> 50,   0.75 -> 100
  40% from relative P/E  2.0x -> 0,  1.0x -> 50,  0.5x -> 100

Labels
  expensive            value score under 30. Penalised in the ranking, not
                       excluded: a great company can still be worth owning.
  priced for perfection  PEG above 4, P/E above 120, or more than 3x its
                       sector's P/E. Not bought at all.

Growth used for PEG: the 3-year profit growth rate, averaged with next year's
analyst estimate when at least two analysts cover the company. Clipped to
3%-40% a year so one unusual year cannot make a stock look free or absurd.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

EXPENSIVE_BELOW = 30.0
LIMITS = dict(peg=4.0, pe=120.0, rel_pe=3.0)


def _lin(v, lo, mid, hi):
    """lo -> 0, mid -> 50, hi -> 100. Works whether lo < hi or lo > hi."""
    if v is None or not np.isfinite(v):
        return None
    if (v - mid) * (lo - mid) >= 0:          # on the lo side of mid
        return float(np.clip(50 * (v - lo) / (mid - lo), 0, 50))
    return float(np.clip(50 + 50 * (v - mid) / (hi - mid), 50, 100))


def eps_now(rec: dict | None) -> float | None:
    """Earnings per share from the latest annual statement, if usable."""
    if not rec or not rec.get("ok"):
        return None
    rows = rec.get("rows") or {}
    ni = (rows.get("net_income") or [None])[0]
    sh = (rows.get("shares") or [None])[0]
    if ni is None or sh is None or sh <= 0:
        return None
    return ni / sh


def pe_now(rec: dict | None, price: float | None) -> float | None:
    """
    Price / EPS. Falls back to the market value Yahoo reported when the
    statements were fetched, scaled by how far the price has moved since.
    Anything outside 1-500 is treated as a data error (usually a currency or
    share-count mismatch), not as a real P/E.
    """
    if price is None or not np.isfinite(price) or price <= 0:
        return None
    e = eps_now(rec)
    pe = price / e if e and e > 0 else None
    if pe is None and rec and rec.get("ok"):
        ni = ((rec.get("rows") or {}).get("net_income") or [None])[0]
        mc, p0 = rec.get("market_cap"), rec.get("price_at_fetch")
        if ni and ni > 0 and mc and p0:
            pe = mc / ni * price / p0
    if pe is None or not (1.0 <= pe <= 500.0):
        return None
    return float(pe)


def growth_for_peg(ni_cagr: float | None, fwd_growth: float | None,
                   coverage: str | None) -> float | None:
    vals = [ni_cagr] if ni_cagr is not None else []
    if fwd_growth is not None and coverage in ("medium", "high"):
        vals.append(fwd_growth)
    if not vals:
        return None
    return float(np.clip(np.mean(vals), 0.03, 0.40))


def value_score(pe: float | None, growth: float | None, sector_pe: float | None) -> dict:
    out = {"pe": pe, "growth": growth, "sector_pe": sector_pe, "peg": None, "rel_pe": None,
           "value": None, "label": None, "exclude": None}
    if pe is None:
        out["label"] = "no valuation data"
        return out
    peg = pe / (growth * 100) if growth else None
    rel = pe / sector_pe if sector_pe else None
    out.update(peg=peg, rel_pe=rel)

    parts = []
    s = _lin(peg, 3.0, 1.5, 0.75)
    if s is not None:
        parts.append((s, 0.6))
    s = _lin(rel, 2.0, 1.0, 0.5)
    if s is not None:
        parts.append((s, 0.4))
    if parts:
        out["value"] = round(sum(a * w for a, w in parts) / sum(w for _, w in parts), 1)

    if (peg is not None and peg > LIMITS["peg"]) or pe > LIMITS["pe"] or \
            (rel is not None and rel > LIMITS["rel_pe"]):
        out["exclude"] = (f"priced for perfection: P/E {pe:.0f}"
                          + (f", PEG {peg:.1f}" if peg is not None else "")
                          + (f", {rel:.1f}x its sector" if rel is not None else ""))
        out["label"] = "priced for perfection"
    elif out["value"] is not None and out["value"] < EXPENSIVE_BELOW:
        out["label"] = "expensive"
    elif out["value"] is not None and out["value"] >= 65:
        out["label"] = "good value"
    else:
        out["label"] = "fair"
    return out


def sector_medians(pes: dict[str, float | None], sector_of: dict[str, str],
                   min_names: int = 5) -> dict[str, float]:
    """Median P/E per sector over every company with a usable P/E. Sectors with
    too few readings fall back to the market-wide median."""
    s = pd.Series({t: v for t, v in pes.items() if v is not None})
    if s.empty:
        return {}
    overall = float(s.median())
    out = {}
    for sec in set(sector_of.values()):
        vals = s[[t for t in s.index if sector_of.get(t) == sec]]
        out[sec] = float(vals.median()) if len(vals) >= min_names else overall
    return out
