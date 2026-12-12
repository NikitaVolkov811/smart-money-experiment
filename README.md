# Can you follow "smart money" in crypto? A falsification experiment

A Telegram bot and a set of backtests that test, with controls and pre-registered criteria, two popular trading ideas:

1. **Large orders and trades reveal informed players**, so you can profit by following them.
2. **Smart Money Concepts (BOS/CHoCH)**, a chart-structure strategy widely taught to retail traders.

**Result: neither idea beats random entries after fees.** The project is mostly about *how* that was established. It covers a live paper-trading bot, 27M+ historical trades and two years of minute candles, plus the backtest traps found and fixed along the way.

> No real money was used. Everything is paper trading or historical simulation.
> Full write-ups: the [research report](docs/report.md) and the [experiment journal](docs/journal.md), with every test's prediction recorded *before* it was run. Russian originals are in [docs/ru](docs/ru).

---

## Stage 1. Live bot: following large orders (Bybit, Dec 2026)

The bot watches the Bybit order book and trade feed over WebSocket for 7 pairs and opens a virtual position on every signal:

- 🧱 **Wall**: a limit order ≥10× its neighbours that stays in the book ≥45 s.
- 💥 **Large trade**: a market order or a series of orders above a per-coin threshold.

Each position is measured at 5, 15 and 60 minutes and compared against **random entries** made at random times.

| Signals | Result after 0.11% fee | vs random entries |
|---|---|---|
| 627 large trades + 1,140 walls | −0.12…−0.16% per trade | not better, for either signal type |

**1,169 of 1,172 walls were pulled before price reached them.** On the second day both directions lost money, so the losses were not a trend effect.

## Stage 2. Anatomy of a crash (Binance, 27.4M trades)

On Dec 4–5, 2026, BTC fell 18.6%. If a hidden seller was distributing at the top, aggressive buying should have been absorbed there. Instead, **absorption at the top was the lowest of the whole period (×0.4)**. The drop started 11 minutes after the public US jobs report.

## Stage 3. Six months of history: is there a footprint before big moves?

- 94 sharp moves (≥2.5% in an hour) on BTC and ETH. Order flow in the 2 hours before pointed the right way 64% of the time (p = 0.01). When the market was quiet before the move, though, it was 56% (p = 0.62). **That is momentum, not foreknowledge.**
- Reverse check: 730 strong-flow signals were followed by a sharp move in **1%** of cases, at −0.06% per trade after fees.

## Stage 4. Smart Money Concepts (BOS/CHoCH, 1h)

The rules were fixed before testing: swing points (3 bars each side, confirmed with a lag), break on candle close, limit entry on retest within 24 h, stop behind the pullback, 2R target, breakeven at 1R, 48 h time exit, 0.11% fee, "stop first" when both levels are hit in one bar.

**Baseline (BTC/ETH/SOL, 1 year, 852 trades):** −0.11% per trade after fees, the same as random entries with identical stops.

Every follow-up test was written into the [journal](docs/journal.md) **before** running, with a prediction, a success criterion and a decision rule:

| # | Test | Outcome |
|---|---|---|
| 1 | 4h trend filter | 34% fewer trades, no improvement. Random entries in the 4h trend did just as well |
| 2 | "Stop hunting" | After a stop-out, price reached the target 29% of the time vs 31% for random stop-outs |
| 3 | Cancel stale setups | Late retests were no worse than the rest |
| 4 | Enter on the break (no retest), **new coins** BNB/XRP/DOGE | ✅ +0.23% per trade after fees, positive in both halves and on all three coins |
| 5 | Same rule, **previous year**, 6 coins | +0.03% per trade: zero after fees. Not confirmed |
| 6 | Filters: liquidity sweep / strong breakout / FVG | Best was +0.18R vs its own control, below the 98.3% (Bonferroni) threshold |
| 7 | "Strong breakout" on held-out data | +0.00R and +0.04R. The effect disappeared |

The only test that passed its own criterion (4) failed on a different year (5). The best of three filters (6) vanished on data it was not selected on (7). It is a textbook case of multiple comparisons.

## Backtest traps found along the way

- **Look-ahead bias**: an early comparison used information only available 24 h later. It was caught by running the test on a synthetic random walk, where no effect can exist.
- **Adverse selection on retest entries**: real breakouts often run away, while failed ones come back and fill the limit order.
- **Trend masquerading as signal**: a trend filter needs its own control, random entries in the same trend.
- **Stop size as a hidden confounder**: wider stops look better in R units by themselves (fees are smaller relative to risk, fewer ambiguous bars). A filter that selects wide stops showed +0.23R on random data. Fix: compare each group with a control that has *the same* stop sizes.
- **Fees missing from R**: R was first computed before fees (~0.05R per trade). This was found at test 5 and fixed everywhere.
- **Multiple comparisons**: three filters means three attempts, hence a stricter threshold and a held-out check for any winner.
- **Laptop sleep**: measurements taken after wake-up used the morning price. Fixed with lateness limits, persisted state and replaying missed minutes from 1m candles.

Each SMC test script was first run on a synthetic random walk, where it must find nothing.

## Repository layout

```
bot.py           live bot: Bybit WebSocket, signals, paper positions, Telegram, daily summary
smc_live.py      SMC strategy on a $1,000 paper account inside the bot
stats.py         print bot statistics from the journals
docs/
  report.md        full research report
  journal.md       experiment journal: timeline and pre-registered tests with outcomes
  ru/              Russian originals of the report (md, pdf) and journal (pdf)
research/
  explore.py       slice the live journal by 9 features
  absorb.py        absorption / hidden-seller analysis on raw trades (Bybit, Binance)
  precursor.py     footprints before sharp moves + reverse check
  smc_backtest.py  SMC backtest with random-entry control (base for the tests below)
  stop_hunt.py     test 2
  stale_test.py    test 3
  bos_now_test.py  tests 4–5
  filters_test.py  tests 6–7
```

## Running

```bash
pip install -r requirements.txt
cp .env.example .env        # add TG_TOKEN and TG_CHAT_ID, or keep DRY_RUN=1 to print to the console
python bot.py

python research/smc_backtest.py                      # downloads 1m candles from data.binance.vision on first run
python research/filters_test.py --filter strength --symbols BNBUSDT,XRPUSDT,DOGEUSDT
```

Python 3.10+. The only dependency is `aiohttp`; the research scripts use the standard library.

## Stack and methods

Python asyncio, aiohttp, Bybit v5 WebSocket (order book snapshots and deltas, trades, reconnects, stale-feed detection) and Telegram Bot API. Journals are CSV with schema rotation and state is persisted to JSON. Historical data comes from Binance Data Vision and Bybit public data.

On the statistics side: control groups, 95% confidence intervals, binomial test, z-scores, Bonferroni correction, split-half stability, held-out coins and years, and pre-registration.

Built in pair-programming with an AI assistant. I set the hypotheses and tasks, checked results against real data, caught the errors in the logs and kept the experiment journal.
