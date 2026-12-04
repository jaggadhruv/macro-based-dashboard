"""
The book: a model portfolio that follows the monthly basket exactly.

It starts with 1.0 in cash. At each monthly review it sells what failed the
hold rules, then puts 10% of its value into each new name until the basket has
10 positions or no qualifying name is left. Winners are not trimmed back to
10%: letting them run is the point of a 6-12 month hold.

Between reviews the only thing that can happen is the crash stop: a standing
order 25% under the entry price. It is checked against every day's low, and
fills at the stop, or at the open if the stock gapped below it.

The book's value is recorded every week next to the index, so "is this making
money?" has a direct answer. It is a paper record: signal-day closing prices,
no costs, no tax.
"""

from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path

STATE = Path(__file__).resolve().parent.parent / "state"
STATE.mkdir(exist_ok=True)
VERSION = 2
LIMITS = dict(events=1500, weeks=600, closed=600, reviews=120)


def new(market: str) -> dict:
    return {"version": VERSION, "market": market, "started": None, "last_run": None,
            "last_review": None, "cash": 1.0, "bench_start": None,
            "open": {}, "closed": [], "events": [], "weeks": [], "reviews": []}


def load(market: str) -> dict:
    path = STATE / f"book_{market}.json"
    if path.exists():
        b = json.loads(path.read_text())
        if b.get("version") == VERSION:
            return b
        # An older book from the previous design. Keep it for reference, start fresh.
        path.rename(STATE / f"book_{market}_v1_archived.json")
    return new(market)


def save(market: str, book: dict) -> None:
    (STATE / f"book_{market}.json").write_text(json.dumps(book, indent=1))


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def begin(book: dict, as_of: str) -> dict:
    """
    Call once at the start of each run. Re-running the same date rolls back to
    the state before that date's first run, so a rerun never double-counts.
    """
    if book["last_run"] and as_of < book["last_run"]:
        raise ValueError(f"data date {as_of} is older than the book's last run "
                         f"{book['last_run']}; refusing to rewrite history")
    if book["last_run"] == as_of and book.get("_before"):
        book = book["_before"]
    snap = copy.deepcopy({k: v for k, v in book.items() if k != "_before"})
    book["_before"] = snap
    return book


def review_due(book: dict, as_of: str) -> bool:
    return book["last_review"] is None or book["last_review"][:7] != as_of[:7]


def value(book: dict, prices: dict[str, float]) -> float:
    v = book["cash"]
    for t, p in book["open"].items():
        v += p["units"] * prices.get(t, p["last"])
    return v


def _log(book, as_of, kind, ticker="", **kw):
    book["events"].append({"date": as_of, "type": kind, "ticker": ticker, **kw})


def _close(book, t, as_of, exit_date, px, reason):
    p = book["open"].pop(t)
    book["cash"] += p["units"] * px
    ret = px / p["entry"] - 1
    book["closed"].insert(0, {"ticker": t, "sector": p["sector"], "date": p["date"],
                              "entry": p["entry"], "exit_date": exit_date, "exit": px,
                              "ret": round(ret, 4), "days": _days(p["date"], exit_date),
                              "reason": reason})
    _log(book, as_of, "SELL", t, price=px, ret=round(ret, 4), note=reason,
         sector=p["sector"], day=exit_date)


def crash_stops(book: dict, as_of: str, check) -> list[str]:
    """check(ticker, position) -> (day, fill) or None. Returns tickers stopped out."""
    out = []
    if not book["last_run"]:
        return out
    for t in list(book["open"]):
        hit = check(t, book["open"][t])
        if hit:
            day, fill = hit
            _close(book, t, as_of, day, fill,
                   f"crash stop: fell 25% below the entry (filled at {fill:,.2f} on {day})")
            out.append(t)
    return out


def apply_review(book: dict, as_of: str, decision: dict, px: dict[str, float],
                 info: dict[str, dict], market_ok: bool, crash_stop: float,
                 n_positions: int) -> dict:
    """Execute a monthly decision at today's closing prices."""
    for t, reason in decision["sell"]:
        if t in book["open"]:
            _close(book, t, as_of, as_of, px.get(t, book["open"][t]["last"]),
                   "monthly review: " + reason)
    nav = value(book, px)
    bought = []
    for t in decision["buy"]:
        p = px.get(t)
        amount = min(nav / n_positions, book["cash"])
        if not p or amount <= 1e-9:
            continue
        book["cash"] -= amount
        i = info.get(t, {})
        book["open"][t] = {"date": as_of, "entry": p, "units": amount / p,
                           "stop": round(p * (1 - crash_stop), 2), "sector": i.get("sector"),
                           "rank_at_entry": i.get("rank"), "score_at_entry": i.get("final"),
                           "peak": p, "last": p}
        _log(book, as_of, "BUY", t, price=p, note=i.get("why", ""), sector=i.get("sector"))
        bought.append(t)
    rec = {"date": as_of, "month": as_of[:7], "market_ok": market_ok,
           "kept": decision["keep"], "bought": bought,
           "sold": [[t, r] for t, r in decision["sell"]],
           "empty": n_positions - len(book["open"]), "note": decision.get("note", ""),
           "basket": [{"ticker": t, **{k: info.get(t, {}).get(k) for k in
                       ("rank", "final", "quality", "value", "tech", "sector")},
                       "action": "new" if t in bought else "kept"}
                      for t in decision["keep"] + bought]}
    book["reviews"] = [r for r in book["reviews"] if r["date"] != as_of]
    book["reviews"].insert(0, rec)
    book["last_review"] = as_of
    _log(book, as_of, "REVIEW", note=f"{len(bought)} bought, {len(decision['sell'])} sold, "
                                     f"{rec['empty']} slot(s) in cash")
    return rec


def finish(book: dict, as_of: str, px: dict[str, float], bench: float | None) -> None:
    for t, p in book["open"].items():
        if t in px:
            p["last"] = px[t]
            p["peak"] = max(p["peak"], px[t])
    if book["started"] is None:
        book["started"] = as_of
        book["bench_start"] = bench
        _log(book, as_of, "START", note="Book started with 1.0 in cash")
    nav = value(book, px)
    rel = (bench / book["bench_start"]) if (bench and book["bench_start"]) else None
    book["weeks"] = [w for w in book["weeks"] if w["date"] != as_of]
    book["weeks"].insert(0, {"date": as_of, "nav": round(nav, 5),
                             "bench": None if rel is None else round(rel, 5),
                             "n_open": len(book["open"]), "cash": round(book["cash"], 5)})
    book["events"] = book["events"][-LIMITS["events"]:]
    book["weeks"] = book["weeks"][:LIMITS["weeks"]]
    book["closed"] = book["closed"][:LIMITS["closed"]]
    book["reviews"] = book["reviews"][:LIMITS["reviews"]]
    book["last_run"] = as_of


def stats(book: dict) -> dict:
    c, w = book["closed"], book["weeks"]
    wins = [x for x in c if x["ret"] > 0]
    nav = w[0]["nav"] if w else 1.0
    bench = w[0]["bench"] if w and w[0]["bench"] is not None else None
    peak, mdd = 0.0, 0.0
    for x in reversed(w):
        peak = max(peak, x["nav"])
        mdd = min(mdd, x["nav"] / peak - 1)
    return {
        "started": book["started"], "nav": nav, "ret": round(nav - 1, 4),
        "bench_ret": None if bench is None else round(bench - 1, 4),
        "max_drawdown": round(mdd, 4), "closed": len(c),
        "win_rate": round(len(wins) / len(c), 3) if c else None,
        "avg_win": round(sum(x["ret"] for x in wins) / len(wins), 4) if wins else None,
        "avg_loss": (round(sum(x["ret"] for x in c if x["ret"] <= 0) / (len(c) - len(wins)), 4)
                     if len(c) > len(wins) else None),
        "avg_days": round(sum(x["days"] for x in c) / len(c)) if c else None,
        "open": len(book["open"]), "cash": round(book["cash"] / nav, 4) if nav else None,
    }
