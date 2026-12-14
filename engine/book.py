"""
The book: memory between runs.

Without this, every run is a fresh snapshot and nothing can ever be marked
"hold" or "sell". The book records each buy signal on the day it fires, then
follows that position every week until an exit rule closes it.

It is a MODEL book. It records signals at the closing price of the day they
fired, not what anyone actually paid, and it ignores costs and taxes. Its
track record is a paper record.

LIFE OF A POSITION
  BUY    the company is in the quality pool and the entry gate passes
  HOLD   it was bought earlier; nothing has broken
  SELL   one exit rule fired (below). The position is closed.

EXIT RULES (any one is enough)
  stop      close at or below the stop. The stop starts 7-15% under the entry
            and moves up to the entry price once the gain reaches 15%, so a
            good winner cannot turn into a loss.
  trend     close more than 3% below the 200-day average
  quality   the company no longer passes the financial gate on fresh
            statements (never on a failed download)

REVIEW FLAGS (shown on a hold, not an automatic sell)
  held 12 months; analysts cutting estimates

Everything that happens is written to an event log and a week-by-week digest,
so a reader who skips a month can see exactly what they missed.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

STATE = Path(__file__).resolve().parent.parent / "state"
STATE.mkdir(exist_ok=True)

RULES = dict(
    breakeven_after=0.15,      # move stop to entry once up this much
    trend_break=0.97,          # sell below 200-day x this
    buy_window_days=42,        # a signal stays buyable this long, if price allows
    cooloff_days=42,           # after a sell, no new signal for this long
    review_days=365,
    max_events=800, max_weeks=160, max_closed=400,
)


def load(market: str) -> dict:
    path = STATE / f"book_{market}.json"
    if path.exists():
        return json.loads(path.read_text())
    return {"market": market, "started": None, "last_run": None,
            "open": {}, "closed": [], "events": [], "weeks": [], "pool": []}


def save(market: str, book: dict) -> None:
    (STATE / f"book_{market}.json").write_text(json.dumps(book, indent=1))


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def update(book: dict, as_of: str, rows: dict, market_ok: bool) -> dict:
    """
    Advance the book by one run.

    rows: {ticker: {price, in_pool, fund_reasons, entry (dict from entry_check),
                    blocks (list of reasons a new buy is not allowed),
                    review (list), theme, rank_score}}
    Returns {ticker: action dict} for every open position after the update.
    Safe to call twice for the same date: the second call changes nothing.
    """
    R = RULES
    if book["last_run"] and as_of < book["last_run"]:
        raise ValueError(f"data date {as_of} is older than the book's last run "
                         f"{book['last_run']}; refusing to rewrite history")

    first_run = book["started"] is None
    if first_run:
        book["started"] = as_of
    ev = book["events"]

    def log(kind, ticker, **kw):
        ev.append({"date": as_of, "type": kind, "ticker": ticker, **kw})

    # ---- pool membership
    now_pool = sorted(t for t, r in rows.items() if r.get("in_pool"))
    prev_pool = set(book.get("pool", []))
    if first_run:
        log("START", "", note=f"Book started with {len(now_pool)} companies in the pool")
    else:
        for t in now_pool:
            if t not in prev_pool:
                log("POOL_IN", t, note="now passes the financial gate")
        for t in sorted(prev_pool - set(now_pool)):
            r = rows.get(t, {})
            if r.get("fund_reasons") is not None:        # judged, and failed
                log("POOL_OUT", t, note="; ".join(r.get("fund_reasons") or [])[:200])
    # a company we could not judge this run keeps its place
    keep = {t for t in prev_pool if t in rows and rows[t].get("fund_reasons") is None
            and not rows[t].get("in_pool")}
    book["pool"] = sorted(set(now_pool) | keep)

    # ---- existing positions
    for t in list(book["open"].keys()):
        pos = book["open"][t]
        r = rows.get(t)
        px = r.get("price") if r else None
        if px is None:
            pos["note"] = "no price this run"
            continue
        pos.pop("note", None)
        pos["last"] = px
        pos["peak"] = max(pos.get("peak", pos["entry"]), px)
        gain = px / pos["entry"] - 1.0
        if pos["peak"] / pos["entry"] - 1.0 >= R["breakeven_after"] and pos["stop"] < pos["entry"]:
            pos["stop"] = pos["entry"]
            pos["stop_note"] = "moved up to entry"

        ma200 = (r.get("entry") or {}).get("ma200")
        reason = None
        if px <= pos["stop"]:
            reason = ("stop hit" if pos["stop"] < pos["entry"]
                      else "fell back to the entry price after a 15%+ gain")
        elif ma200 and px < ma200 * R["trend_break"]:
            reason = "closed more than 3% below its 200-day average"
        elif not r.get("in_pool") and r.get("fund_reasons") is not None:
            reason = "no longer passes the financial gate: " + \
                     "; ".join(r.get("fund_reasons") or [])[:160]

        if reason:
            closed = {**pos, "ticker": t, "exit_date": as_of, "exit": px,
                      "ret": round(gain, 4), "days": _days(pos["date"], as_of),
                      "reason": reason}
            book["closed"].insert(0, closed)
            del book["open"][t]
            log("SELL", t, price=px, ret=round(gain, 4), days=closed["days"],
                note=reason, theme=pos.get("theme"))

    # ---- new positions
    # closed is newest-first: keep each company's LATEST exit, not its oldest
    recently_sold: dict[str, str] = {}
    for c in book["closed"]:
        recently_sold.setdefault(c["ticker"], c["exit_date"])
    for t, r in rows.items():
        if t in book["open"] or not r.get("in_pool"):
            continue
        e = r.get("entry") or {}
        if e.get("state") != "buy" or r.get("blocks") or not market_ok:
            continue
        if t in recently_sold and _days(recently_sold[t], as_of) < R["cooloff_days"]:
            continue
        book["open"][t] = {
            "date": as_of, "entry": e["price"], "stop": e["stop"],
            "stop0": e["stop"], "risk_pct": e["risk_pct"], "buy_max": e["buy_max"],
            "setup": e["setup"], "why": e["why"], "theme": r.get("theme"),
            "peak": e["price"], "last": e["price"],
        }
        log("BUY", t, price=e["price"], stop=e["stop"], note=e["why"],
            setup=e["setup"], theme=r.get("theme"))

    # ---- action for every open position
    actions = {}
    for t, pos in book["open"].items():
        r = rows.get(t) or {}
        e = r.get("entry") or {}
        px = pos["last"]
        age = _days(pos["date"], as_of)
        blocks = list(r.get("blocks") or []) + ([] if market_ok else ["market is weak"])
        fresh = e.get("state") == "buy"
        in_window = (age <= R["buy_window_days"] and px <= pos["buy_max"]
                     and px > pos["stop"] and e.get("state") in ("buy", "watch")
                     and (e.get("ext") or 0) < 2.5)
        if (fresh or in_window) and not blocks:
            # a late buyer uses today's levels if the gate passes again today
            actions[t] = {"action": "BUY", "fresh_today": fresh,
                          "buy_max": e["buy_max"] if fresh else pos["buy_max"],
                          "stop_for_buyer": e["stop"] if fresh else pos["stop"],
                          "risk_for_buyer": (e["risk_pct"] if fresh
                                             else round(1 - pos["stop"] / px, 4))}
        else:
            why = ("; ".join(blocks) if blocks and (fresh or in_window)
                   else "price has moved past the buy zone" if px > pos["buy_max"]
                   else "signal is more than six weeks old" if age > R["buy_window_days"]
                   else "not in a buy zone now")
            actions[t] = {"action": "HOLD", "no_add": why}
        review = list(r.get("review") or [])
        if age >= R["review_days"]:
            review.insert(0, "held 12 months: re-check, then keep or take profit")
        actions[t]["review"] = review
        actions[t]["days"] = age

    # ---- weekly digest (replaced if this date was already processed)
    today = [x for x in ev if x["date"] == as_of]
    digest = {
        "date": as_of, "market_ok": market_ok,
        "bought": [x["ticker"] for x in today if x["type"] == "BUY"],
        "sold": [{"ticker": x["ticker"], "ret": x.get("ret")} for x in today if x["type"] == "SELL"],
        "pool_in": [x["ticker"] for x in today if x["type"] == "POOL_IN"],
        "pool_out": [x["ticker"] for x in today if x["type"] == "POOL_OUT"],
        "buy_list": sorted(t for t, a in actions.items() if a["action"] == "BUY"),
        "n_open": len(book["open"]), "n_pool": len(now_pool),
    }
    book["weeks"] = [w for w in book["weeks"] if w["date"] != as_of]
    book["weeks"].insert(0, digest)

    book["events"] = ev[-R["max_events"]:]
    book["weeks"] = book["weeks"][:R["max_weeks"]]
    book["closed"] = book["closed"][:R["max_closed"]]
    book["last_run"] = as_of
    return actions


def stats(book: dict) -> dict:
    c = book["closed"]
    o = list(book["open"].values())
    wins = [x for x in c if x["ret"] > 0]
    return {
        "started": book["started"],
        "closed": len(c),
        "win_rate": round(len(wins) / len(c), 3) if c else None,
        "avg_ret": round(sum(x["ret"] for x in c) / len(c), 4) if c else None,
        "avg_win": round(sum(x["ret"] for x in wins) / len(wins), 4) if wins else None,
        "avg_loss": (round(sum(x["ret"] for x in c if x["ret"] <= 0) / (len(c) - len(wins)), 4)
                     if len(c) > len(wins) else None),
        "avg_days": round(sum(x["days"] for x in c) / len(c)) if c else None,
        "open": len(o),
        "open_avg_ret": (round(sum(p["last"] / p["entry"] - 1 for p in o) / len(o), 4)
                         if o else None),
    }
