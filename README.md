# Quality pool: buy, hold, sell

A free-data screen for Indian and US shares, built for 6 to 12 month holds.

1. **Financial gate**: three to four years of statements decide which companies are in the
   quality pool.
2. **Entry gate**: a pool company becomes a buy only when its price is in a sensible place.
3. **Book**: every buy is remembered and followed each week until an exit rule sells it.

Not investment advice.

```
pip install -r requirements.txt
python run.py
```

| File | What it covers |
|---|---|
| `HOW_TO_USE.md` | **Start here.** The monthly routine and every rule |
| `PUBLISH.md` | Hosting it free on GitHub Pages, refreshed weekly |
| `archive/` | Documents from the previous version |

```
run.py                 the only command
themes.py              the universe of companies, by sector      <- edit to add or remove
engine/fundamentals.py financial gate                            <- thresholds at the top
engine/entry.py        entry gate, buy zone, stop
engine/book.py         buy / hold / sell memory, exits, history
engine/quality.py      "is this stock falling" test
engine/forward.py      analyst estimate revisions
engine/ranking.py      sector scores and zones (context)
docs/                  the website (Plan, Quality pool, History)
state/                 the book and the statement cache; committed weekly, never delete
```
