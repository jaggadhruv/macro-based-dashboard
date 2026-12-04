"""
Price fetching with an immutable local cache.

Stores full OHLCV, not just close. High/low are needed for a true ATR (gaps
matter), volume for relative volume. One parquet per field keeps each file
simple and lets you load only what a given job needs.

Never delete data/prices/. Replaying last month's data through this month's
code is the only honest way to test whether a change improved anything.
"""

from __future__ import annotations

import time
from pathlib import Path

import pandas as pd

DATA = Path(__file__).resolve().parent.parent / "data" / "prices"
DATA.mkdir(parents=True, exist_ok=True)

FIELDS = ("Close", "Open", "High", "Low", "Volume")
EXCHANGE_TZ = {"india": "Asia/Kolkata", "us": "America/New_York"}


def tidy_dates(df: pd.DataFrame, market: str | None = None) -> pd.DataFrame:
    """One row per trading day, plain dates, sorted.

    Yahoo does not always stamp a day the same way. Depending on the yfinance
    version and the batch, an NSE session can arrive as 2026-12-04 00:00, as
    2026-12-04 00:00+05:30, or converted to UTC as 2026-12-03 18:30. Mixed in
    one file, a single trading day becomes two or three half-empty rows, and
    the 200-day and 52-week windows then see gaps everywhere. Here every stamp
    is moved to the exchange's own calendar date and the pieces of each day
    are merged (latest non-empty value per ticker wins)."""
    if df is None or df.empty:
        return df
    tz = EXCHANGE_TZ.get(market, "UTC")

    def one(ts):
        try:
            ts = pd.Timestamp(ts)
        except Exception:
            return pd.NaT
        if ts is pd.NaT:
            return pd.NaT
        if ts.tzinfo is not None:
            ts = ts.tz_convert(tz).tz_localize(None)
        elif market == "india" and ts.hour == 18 and ts.minute == 30:
            # Exactly 18:30 is IST midnight written in UTC: it belongs to the
            # next day. Any other time (e.g. 15:29, the last trade on the
            # latest bar) is a time ON that day and stays where it is.
            ts = ts + pd.Timedelta(days=1)
        return ts.normalize()

    idx = pd.DatetimeIndex([one(t) for t in df.index])
    out = df.copy()
    out.index = idx
    out = out[out.index.notna()]
    if out.index.has_duplicates:
        out = out.groupby(level=0).last()
    return out.sort_index()


def fetch_ohlcv(
    tickers: list[str],
    start: str = "2015-01-01",
    end: str | None = None,
    batch: int = 40,
    pause: float = 1.0,
    market: str | None = None,
) -> dict[str, pd.DataFrame]:
    """
    Returns {field: DataFrame(index=date, columns=ticker)}.

    Indian tickers need the .NS suffix (RELIANCE.NS). US tickers are bare (AAPL).
    """
    import yfinance as yf

    collected = {f: [] for f in FIELDS}

    for i in range(0, len(tickers), batch):
        chunk = tickers[i : i + batch]
        print(f"  fetching {i + 1}-{i + len(chunk)} of {len(tickers)}...")
        df = yf.download(
            chunk, start=start, end=end,
            auto_adjust=True, progress=False, threads=True, group_by="column",
        )
        if df.empty:
            continue
        for f in FIELDS:
            if isinstance(df.columns, pd.MultiIndex):
                if f in df.columns.get_level_values(0):
                    collected[f].append(tidy_dates(df[f], market))
            elif f in df.columns:
                sub = df[[f]].copy()
                sub.columns = chunk[:1]
                collected[f].append(tidy_dates(sub, market))
        time.sleep(pause)

    out = {}
    for f, frames in collected.items():
        if frames:
            m = pd.concat(frames, axis=1)
            out[f] = tidy_dates(m.loc[:, ~m.columns.duplicated()], market)
    if "Close" not in out:
        raise RuntimeError("No close data returned. Check tickers and connectivity.")
    return out


def update_cache(
    market: str,
    tickers: list[str],
    start: str = "2015-01-01",
    incremental: bool = True,
    overlap_days: int = 10,
) -> dict:
    """
    Fetch, merge into the cache, save, return the full history per field.

    Incremental by default: when a cache already exists, only the window since
    its last date (minus `overlap_days`) is downloaded. A daily refresh then
    pulls a couple of weeks rather than ten years, which is roughly a hundred
    times less traffic and far less likely to be rate-limited -- the difference
    between a scheduled job that survives and one that gets blocked.

    The overlap matters: the last few cached rows may have been provisional, and
    splits or dividend adjustments restate history. Re-fetching a short tail and
    letting new data win on overlap picks those corrections up.

    Any ticker absent from the cache is fetched in full regardless, since a
    newly added name has no history to be incremental about.
    """
    path_close = DATA / f"{market}_close.parquet"
    fetch_start, known = start, set()

    if incremental and path_close.exists():
        try:
            cached = tidy_dates(pd.read_parquet(path_close), market)
            known = set(cached.columns)
            last = cached.index[-1]
            fetch_start = (last - pd.Timedelta(days=overlap_days)).strftime("%Y-%m-%d")
        except Exception as e:
            print(f"  cache unreadable ({e}); downloading in full")
            fetch_start, known = start, set()

    new_tickers = [t for t in tickers if t not in known]
    known_tickers = [t for t in tickers if t in known]

    collected: dict[str, list[pd.DataFrame]] = {}

    if known_tickers and fetch_start != start:
        print(f"  incremental: {len(known_tickers)} tickers from {fetch_start}")
        part = fetch_ohlcv(known_tickers, start=fetch_start, market=market)
        for f, df in part.items():
            collected.setdefault(f, []).append(df)

    if new_tickers:
        print(f"  full history: {len(new_tickers)} new tickers from {start}")
        part = fetch_ohlcv(new_tickers, start=start, market=market)
        for f, df in part.items():
            collected.setdefault(f, []).append(df)

    if not collected:
        print(f"  nothing to fetch; loading cache")
        return load_ohlcv(market)

    merged = {}
    for f, frames in collected.items():
        new = pd.concat(frames, axis=1)
        new = tidy_dates(new.loc[:, ~new.columns.duplicated()], market)

        path = DATA / f"{market}_{f.lower()}.parquet"
        if path.exists() and incremental:      # a fresh download replaces the file outright
            old = tidy_dates(pd.read_parquet(path), market)   # also repairs an older cache
            if fetch_start != start:
                # Inside the re-downloaded window the fresh data is the truth:
                # drop saved dates it does not have (e.g. a 'Saturday' row left
                # by an earlier date bug), instead of keeping them forever.
                win = old.index >= pd.Timestamp(fetch_start)
                ghost = win & ~old.index.isin(new.index)
                if ghost.any():
                    print(f"  removed {int(ghost.sum())} saved date(s) the source does not have: "
                          + ", ".join(d.strftime('%Y-%m-%d') for d in old.index[ghost][:5]))
                    old = old.loc[~ghost]
            # New data wins on overlapping dates, so restatements are picked up.
            m = new.combine_first(old)
            m = m.reindex(columns=sorted(set(old.columns) | set(new.columns)))
        else:
            m = new
        m = m.sort_index()
        m.to_parquet(path)
        merged[f] = m

    for f in FIELDS:
        if f not in merged:
            fp = DATA / f"{market}_{f.lower()}.parquet"
            if fp.exists():
                merged[f] = tidy_dates(pd.read_parquet(fp), market)

    c = merged["Close"]
    print(f"  cached {c.shape[1]} tickers x {c.shape[0]} days, "
          f"through {c.index[-1].date()}")
    return merged


def load_ohlcv(market: str) -> dict[str, pd.DataFrame]:
    out = {}
    for f in FIELDS:
        path = DATA / f"{market}_{f.lower()}.parquet"
        if path.exists():
            out[f] = tidy_dates(pd.read_parquet(path), market)
    if "Close" not in out:
        raise FileNotFoundError(
            f"No close cache for '{market}' in {DATA}. Run with --refresh first."
        )
    return out


def load_cache(market: str) -> pd.DataFrame:
    """Close prices only. Kept for code that does not need OHLCV."""
    return load_ohlcv(market)["Close"]


def coverage_report(prices: pd.DataFrame, min_days: int = 500) -> pd.DataFrame:
    """
    Which tickers have enough history, and which have gone stale.
    Run this every time -- silent gaps are the main failure mode of free data.
    """
    last = prices.index[-1]
    rows = []
    for col in prices.columns:
        s = prices[col].dropna()
        rows.append({
            "ticker": col,
            "days": len(s),
            "first": s.index[0].date() if len(s) else None,
            "last": s.index[-1].date() if len(s) else None,
            "stale_days": (last - s.index[-1]).days if len(s) else None,
            "usable": len(s) >= min_days,
        })
    return pd.DataFrame(rows).sort_values("days")
