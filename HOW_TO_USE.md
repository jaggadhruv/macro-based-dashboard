# How to use this

The tool answers one question: **what do I do now?** It runs every week on its own. You
look once a month. Nothing is lost in between, because every buy, sell and pool change is
written to a history.

---

## The monthly routine (about 15 minutes)

Open the site. On the **Plan** page, pick "35 days" or "since my last visit", then go top
to bottom:

| Block | What it means | What you do |
|---|---|---|
| **Sell** (red) | An exit rule fired on something bought earlier | If you own it, sell it |
| **Buy** (green) | In the quality pool and in a buy zone today | Buy from the top, only at or below "buy up to", and place the stop the same day |
| **Hold** | Bought earlier, nothing has broken | Nothing. Do not add |
| **Watch** (amber) | In the pool, price not in a buy zone | Set a price alert at the "alert at" level |

If **Sell** and **Buy** are both empty, you are done. That is a normal month.

Two conveniences that stay in your browser and are never uploaded:

- **Your capital.** Type it in and every buy shows an amount, a share count and the loss
  if the stop is hit.
- **"mine".** Mark what you actually bought. Those rows are highlighted, and a sell on one
  of them says "you own this".

---

## How a company gets onto the buy list

### Gate 1. The financial gate (which companies)

Three to four years of annual statements. A company must pass **every** test.

| Test | India | US |
|---|---|---|
| Size | at least Rs 5,000 cr | at least $5 bn |
| Sales growth, 3 years, a year | 10% | 7% |
| Sales up in | 2 of 3 years | same |
| Profit growth, 3 years, a year | 10% | 7% |
| Profit up in | 2 of 3 years | same |
| Loss-making years | none | none |
| Latest-year profit | not down more than 10% | same |
| Return on capital, average / latest | 15% / 12% | 12% / 10% |
| Net debt to operating profit | at most 2.5x | same |
| Interest cover (if it has net debt) | at least 4x | same |
| Cash from operations vs profit, 3 years | at least 70% | same |
| Share count growth a year | at most 4% | same |
| Operating margin | not more than 4 points under its own average | same |

Banks and lenders are judged on size, growth, no losses and return on equity (14% average
in India, 12% in the US), because debt and cash-flow ratios mean nothing for a bank.

The **Quality pool** page shows every company, every test and the company's own number.

### Gate 2. The entry gate (when)

A pool company is a buy only when all of these hold:

1. **It is not falling.** Above a rising 200-day average, within 25% of its 52-week high,
   up over six months, no new 52-week low in six months.
2. **The price is in a buy zone.** Either a pullback to its rising 50-day average (from 3%
   below to 6% above it), or a fresh breakout over its previous three-month high (within
   two weeks, within 5% of that level).
3. **It is not stretched** above its averages.
4. **Nothing blocks it.** The market index is above its own 200-day average, the company's
   sector is not in the avoid zone, and analysts are not cutting its earnings estimates.

### The stop and the size

Every buy has a stop 7% to 15% below the entry, under the recent low and the 50-day
average. Size is set so that a stopped trade costs about 1% of your capital, capped at 10%
per position:

```
size = 1% / risk          risk 10%  ->  10% of capital
                          risk 14%  ->   7% of capital
```

Aim for 10 to 15 positions and no more than 3 from one sector. The tool ranks; it does not
limit how many buys it shows.

---

## When a holding is sold

Any one of these closes it:

- **Stop.** Close at or below the stop. Once a position is 15% ahead, the stop moves up to
  your entry price, so a good winner cannot become a loss.
- **Trend.** Close more than 3% below the 200-day average.
- **Quality.** Fresh statements no longer pass the financial gate.

Two things are flagged for you to judge and do not sell automatically: a position held 12
months, and analysts cutting estimates on something you hold.

After a sale, the same company cannot be bought again for six weeks.

---

## History: what you missed

- **Plan page**, top: "Since 9 Oct: 3 bought, 2 sold, 1 joined the pool".
- **History page**: one row per weekly run, every closed position with the rule that closed
  it, and the full event log.
- All of it lives in `state/book_<market>.json`, committed to the repository every week, so
  the record cannot be quietly rewritten.

---

## What this tool cannot tell you

- **The book is a paper record.** It notes each signal at that day's closing price and
  ignores costs and tax. If you buy three weeks later at a different price, your result
  differs. A 6 to 12 month hold in India is also inside the short-term tax window.
- **It has no track record yet.** The book starts on its first run. It will take a year or
  two of signals before the numbers at the bottom of the Plan page mean anything.
- **Yahoo's statements can be late, restated or wrong**, and coverage of smaller Indian
  companies is thin. A company with too little data is not judged and is not in the pool.
  Bad-loan ratios of banks are not available and are not checked.
- **A failed download never causes a sell.** The last good statements are kept and the row
  is marked "stale".
- **The stop is not a guarantee.** Prices can gap through it.
- A big winner is only sold when it loses its 200-day average or falls back to your entry
  price, so it can give back a large part of its gain first. That is the cost of letting
  winners run for 6 to 12 months.

Not investment advice. A screen for your own research.

---

## Commands

```
python run.py                    everything, then opens the site locally
python run.py --market india     one market
python run.py --no-serve         write files only
python run.py --offline          no downloads; use what is cached
python run.py --check INFY.NS    one company: its statements and every test
```

Run `--check` on two or three companies you know well before trusting the pool. It prints
the raw statement rows next to each test, so a wrong number from Yahoo is easy to spot.

To change a rule, edit the numbers at the top of `engine/fundamentals.py` (financial gate),
`engine/entry.py` (entry gate) or `engine/book.py` (exits). Change them for a reason you
can state, not because last month disappointed.
