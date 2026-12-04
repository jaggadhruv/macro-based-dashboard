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

Three to four years of annual statements. A company must pass **every** test.

| Test | India | US |
|---|---|---|
| Size | at least Rs 5,000 cr | at least $5 bn |
| Sales growth, 3 years, per year | 10% | 7% |
| Sales up in | 2 of 3 years | same |
| Profit growth, 3 years, per year | 10% | 7% |
| Profit up in | 2 of 3 years | same |
| Loss-making years | none | none |
| Latest-year profit | not down more than 10% | same |
| Return on capital, average / latest | 15% / 12% | 12% / 10% |
| Net debt to operating profit | at most 2.5x | same |
| Interest cover (if it has net debt) | at least 4x | same |
| Cash from operations vs profit | at least 70% | same |
| Share count growth per year | at most 4% | same |
| Operating margin | not more than 4 points under its own average | same |

Banks are judged on size, growth, no losses and return on equity: 14% average in India,
12% in the US. The **Quality pool** page shows every test with each company's own number.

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
- **not falling**: above a rising 200-day average, within 25% of its 52-week high, up over
  six months, no new 52-week low in six months
- analysts are not cutting earnings estimates by more than 5%
- not priced for perfection
- its sector is not in the avoid zone
- the market index is not in a downtrend (below a *falling* 200-day average)

### Step 4. Filling the basket

- The **top 3 sectors** (6-month and 3-month strength plus breadth) are used first. If they
  run out of qualifying companies, the next sectors are used, never an avoid sector.
- **10 positions at most, 4 per sector at most.**
- If fewer than 10 companies pass, the rest stays in cash. It never buys a weak name to
  fill a slot.

---

## When a holding is sold

**At the monthly review**, if any of these is true:

- it no longer passes the financial gate on fresh statements
- it closed more than 5% below its 200-day average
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
