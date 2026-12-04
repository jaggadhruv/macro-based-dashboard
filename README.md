# Quality basket

A free-data tool for Indian and US shares. Once a month it picks 10 stocks to hold for 6 to
12 months, ranked 50% on fundamental quality, 30% on value for the current price and 20% on
the chart. It tracks the basket against the index and keeps a full history.

Not investment advice.

```
pip install -r requirements.txt
python run.py
```

| File | What it covers |
|---|---|
| `HOW_TO_USE.md` | **Start here.** The monthly routine and every rule |
| `PUBLISH.md` | Hosting it free on GitHub Pages, refreshed weekly |
| `archive/` | Documents from earlier versions |

```
run.py                  the only command
universe/india.csv      Indian companies, one NSE symbol per line (Nifty 500)  <- replace to update
universe/us.csv         US companies, one symbol per line (S&P 500)            <- replace to update
universe.py             reads those two files; sectors come from Yahoo
engine/fundamentals.py  financial gate                            <- thresholds at the top
engine/valuation.py     P/E, PEG, value score
engine/basket.py        sectors, technical score, gates, monthly decisions  <- weights at the top
engine/book.py          the model basket: reviews, crash stops, value vs index, history
engine/backtest.py      price-only backtest of the basket rules
engine/forward.py       analyst estimate revisions
docs/                   the website: Basket, Quality pool, History, Backtest
state/                  the basket and the statement cache; committed weekly, never delete
```
