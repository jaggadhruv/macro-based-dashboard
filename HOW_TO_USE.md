# How to use this

Once a month the tool picks a basket of **10 stocks** to hold for 6 to 12 months. It
uses fundamentals first, then price, then the chart. It runs every week on its own,
and you only act once a month.

---

## The monthly routine (10 minutes)

The review runs automatically in the first weekly run of each month (Saturday morning
in India). Open the **Basket** page after that and do what the "What to do" box says:

1. **Sell** what the review sold.
2. **Buy** the new names, each with about 10% of your capital, and never above its
   "buy up to" price. If a stock is already above that price, skip it until next month.
3. **Place a stop with your broker** 25% under what you paid, for every new position.
   In India use a GTT order.
4. **Leave the kept names alone.** Winners are not trimmed back to 10%.

Between reviews, do nothing. Only the 25% stop can sell between reviews, and it is
already sitting with your broker.

If you skip a month, the **History** page lists every review and every week. Nothing is
lost.

---

## How the 10 are chosen

### Step 1. The financial gate (which companies may be bought at all)

Three to four years of annual statements. **Hard tests must all pass.** A company may miss
**up to two soft tests**, and each miss lowers its quality score by 6 points.

| Test | Kind | India | US |
|---|---|---|---|
| Size | hard | at least Rs 5,000 cr | at least $5 bn |
| Loss-making years | hard | none | none |
| Profit growth, 3 years, per year | hard | 8% | 6% |
| Return on capital, average | hard | 15% | 12% |
| Net debt to operating profit | hard | at most 3x | same |
| Interest cover (if it has net debt) | hard | at least 3x | same |
| Sales growth, 3 years, per year | soft | 10% | 6% |
| Sales up in | soft | 2 of 3 years | same |
| Profit up in | soft | 2 of 3 years | same |
| Latest-year profit | soft | not down more than 15% | same |
| Return on capital, latest | soft | 12% | 10% |
| Cash from operations vs profit | soft | at least 60% | same |
| Share count growth per year | soft | at most 5% | same |
| Operating margin | soft | not more than 4 points under its own average | same |

Banks: size, no losses, profit growth and average return on equity (13% India, 11% US)
are hard. Sales growth, sales and profit consistency, and latest return on equity are soft.

Why two kinds: when all 14 tests were hard, about 80-90% of companies failed, including
good businesses with one slow year of cash flow or one margin dip. The hard tests are the
quality you asked to keep. The soft ones now cost points instead of excluding a company.

### Step 2. The score (how they are ranked)

```
score = 50% quality + 30% value + 20% technical
```

**Quality (0 to 100).** Growth, return on capital, cash conversion, low debt, and
consistency across the years.

**Value (0 to 100).** Is today's price reasonable for what the company delivers?

- **PEG**: today's P/E divided by the company's profit growth rate. A P/E of 30 for 30%
  growth (PEG 1.0) is better value than a P/E of 20 for 5% growth (PEG 4.0).
- **Relative P/E**: its P/E against the median of its own sector. IT always trades higher
  than banks, so a P/E is only high compared with its peers.
- **Expensive** (value under 30) loses points but can still be bought if everything else
  is excellent.
- **Priced for perfection** (PEG above 4, P/E above 120, or more than 3 times its sector)
  is never bought.

**Technical (0 to 100).** It mostly measures strength over the last 12 months against the
index, skipping the most recent month. It also marks down stocks that are stretched far
above their 20-day average.

### Step 3. Gates for a new buy (all must pass)

- passes the financial gate
- **holding up against the index**:
  - price at least 97% of its 200-day average
  - no more than 30% below its 52-week high
  - 6-month return no worse than the index's minus 5 points
  - no new 52-week low in the last 3 months
- analysts are not cutting earnings estimates by 7% or more
- not priced for perfection
- its sector is not in the avoid zone

"Holding up" is relative on purpose. In a falling market, a stock down 8% while the index is
down 12% is showing strength. The earlier rule required an absolute rise and a rising
200-day average, which in a correction removed almost everything, including the strongest
names.

### Step 4. Filling the basket

- The **top 3 sectors** (6-month and 3-month strength plus breadth) are used first. If they
  run out of qualifying companies, the next sectors are used, never an avoid sector.
- **10 positions at most, 4 per sector at most.**
- If fewer than 10 companies pass, the rest stays in cash. It never buys a weak name to
  fill a slot.
- **Weak market** (index below a *falling* 200-day average): the basket is capped at **5**
  positions, and new buys come only from the leading sectors. Earlier it bought nothing at
  all in a weak market. Now it buys the strongest names and holds more cash. The cap is
  `weak_market_max` in `engine/basket.py`.

---

## When a holding is sold

**At the monthly review**, if any of these is true:

- it no longer passes the financial gate on fresh statements
- it closed more than 8% below its 200-day average
- analysts are cutting its estimates
- its sector moved to the avoid zone
- it has been held for **6 months or more** and fell into the bottom half of the ranking
  (or out of the top 20, if fewer than 40 companies are eligible)

**At any time**, the **25% crash stop**. It is checked against every day's low. If a
stock opens below the stop after bad news, the fill is the opening price, as it would be
at your broker.

The rules to stay in are deliberately looser than the rules to get in. If they were the
same, a stock sitting near the line would be bought and sold every month. In testing, a
tight rank rule replaced 6 of 10 names a month. The current rules replace about one a
month, an average hold of 9 to 11 months.

---

## If the basket looks thin

The Basket page has two sections for this:

- **Missed by one test** lists companies that passed everything except one gate, with the
  gate named. These are good candidates for your own research.
- **How the list narrowed** shows how many companies each gate removed this month, and the
  most common reasons.

If one gate removes most of the list month after month, that gate is too strict for this
market. Change its number at the top of the file named in the last section, then check the
backtest. Don't loosen the hard financial tests: they are what keeps quality high.

---

## The two numbers to watch

**Basket against the index** (top of the Basket page and the History chart). This is the
real scoreboard. Judge it over 12 months or more, not weeks. Any 10 stocks will trail the
index in some months.

**The backtest** (Backtest page). This tests the price-based rules on past prices from
2016. Read its warning first:

- It cannot test the financial gate or the valuation score. Free data does not show what
  the statements said in past years.
- It uses today's list of companies, which flatters every result. Compare the strategy
  with the **equal-weight** line, which has the same bias, rather than with the index.

If the strategy does not beat equal weight over the backtest, the sector and chart rules
are not adding anything, and you would be better off with the quality pool alone.

---

## The universe: which companies are considered

Two plain lists, one ticker per line, with the header `ticker`:

- `universe/india.csv`: the **Nifty 500**, as NSE symbols (`RELIANCE`, `M&M`). The tool
  adds `.NS` itself.
- `universe/us.csv`: the **S&P 500** (`AAPL`, `BRK.B`). The tool turns `BRK.B` into
  Yahoo's `BRK-B` itself.

**Updating them** (once a quarter, after the index changes in March, June, September and
December): download the latest Nifty 500 list from niftyindices.com and the latest
S&P 500 constituents, copy the symbol column into these files, and upload them. Blank lines
and lines starting with `#` are ignored, so you can leave notes. A ticker that stops
trading is listed in the page's data warnings.

**Sectors** are not kept in these files. Each company's sector comes from Yahoo with its
financial statements, so both markets use the same 11 standard sectors (Technology,
Financial Services, Healthcare, Industrials, Consumer Cyclical, Consumer Defensive,
Energy, Basic Materials, Utilities, Real Estate, Communication Services). A company
whose statements have not downloaded yet has no sector and waits until they do.

**One share class per company**: where a company has two tickers (GOOGL and GOOG), the
basket holds at most one of them.

The first run after adding many new tickers is slow: it downloads ten years of prices and
the statements for each new company. If Yahoo stops answering part-way, the rest are
picked up on the next run.

---

## What this tool cannot do

- **It cannot see news.** A deal, a fraud or a guidance cut can drop a stock 30% in two
  days. The 25% stop and having 10 names are the only protection.
- **The basket is a paper record**: review-day closing prices, no costs, no tax. A 6 to 12
  month hold in India is short-term for tax.
- **Yahoo's data can be wrong or late.** Run `python run.py --check TICKER` on a company
  you know to see the raw numbers next to each test.
- **It is not advice.** It is a screen for your own research.

---

## Commands

```
python run.py                    everything; opens the site locally
python run.py --market india     one market
python run.py --no-serve         write files only
python run.py --no-backtest      skip the backtest
python run.py --check INFY.NS    one company: statements, every test, earnings per share
```

The rules sit at the top of three files: `engine/fundamentals.py` (financial gate),
`engine/valuation.py` (value score) and `engine/basket.py` (score weights, basket size,
sector limit, stop, hold rules). Change a rule only for a reason you can state, and check
the backtest afterwards.
