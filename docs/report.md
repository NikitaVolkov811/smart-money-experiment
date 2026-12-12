# Experiment: can "smart money" be tracked through large volume?

December 6, 2026 · Nikita Volkov

## Summary

The hypothesis was not confirmed. Using visible market data (order book, large trades, buy/sell flow), "smart money" in BTC and ETH cannot be tracked in advance well enough to cover fees.

The check went through four stages, all without real money:

1. **Live bot on Bybit, December 4–6, 2026.** About 1,800 virtual trades following large limit orders and market orders. No better than a random entry: −0.12…−0.16% per trade after fees.
2. **Anatomy of the BTC crash on December 4–5**, using 27.4M Binance trades. At the top before the −18.6% drop, absorption was the lowest of the whole period (×0.4). The drop was triggered by the public US jobs report.
3. **Six months of Binance history: 94 sharp moves and 730 strong-flow signals.** Before moves, flow points their way more often (64%), but that is momentum of a move already under way. With a quiet price beforehand it guesses 56% (p = 0.62), and after strong flow a sharp move follows in only 1% of cases.
4. **Smart Money Concepts strategy (BOS/CHoCH) on the 1h chart, one year of history, 6 coins.** The base version is indistinguishable from random entries (−0.11% per trade after fees). Seven tests with predictions written before running (filters, stops, entry right on the break) gave no stable edge on data they were not tuned on.

## Hypothesis and research question

Initial idea: large players sometimes know about important events before the market and leave a footprint in the order book, so they can be followed.

The trigger was the NVIDIA case in November 2026. Jensen Huang left the CEO post on November 12, on November 17 the board said it would not bring him back, and on November 23 it [reinstated him](https://www.sec.gov/Archives/edgar/data/0001045810/000104581026000090/nov23pressrelease.htm). The SEC filing gives November 22, a Saturday, as the event date, and the announcement came out on Monday at 8:55 New York time. NVIDIA shares [rose 31.48%](https://www.cnn.com/2026/11/23/markets/us-stocks-rebound-intl) that day. A weekend passed between the decision and the announcement, so someone could have known in advance.

The hypothesis was refined along the way. Four forms of it were tested:

1. **Wall.** The largest limit order in the book shows where the price will go.
2. **Large trade.** A large market order or a series of orders shows the direction.
3. **Hidden player.** Before a sharp move, a large player quietly (iceberg) sells at the top or buys at the bottom. The footprint is a lot of opposing trades at one price that the price cannot break.
4. **Flow.** The imbalance of market buys vs sells over the 2 hours before a move predicts its direction, especially before unscheduled news.

**Confirmation criteria**, set before testing:

- mean result after fees above zero with a margin for error (95%);
- result better than the "coin flip", a random entry at a random moment;
- works for following buyers and sellers separately, otherwise it is the market trend;
- holds over different time periods;
- at least 100 signals per group for a verdict;
- the effect has an explanation, not just a number.

## Tools and data

All work was done in Python on a Windows laptop. The code was written in pair with an AI assistant (Claude); running, observing and interpreting were mine.

| Component | What it does | Data |
| --- | --- | --- |
| `bot.py` | Watches the order book and trade feed in real time, opens virtual positions, keeps a journal, sends signals and statistics to Telegram | Bybit v5 public WebSocket (USDT perpetuals) |
| `stats.py`, `explore.py` | Journal summary, verdict per group, slicing by 9 features | Bot journal `signals.csv`, `baseline.csv` |
| `absorb.py` | Looks for absorption (a hidden player) at tops and bottoms using the full trade history | Trade archives of [Bybit](https://public.bybit.com/trading/) and [Binance](https://data.binance.vision) (aggTrades) |
| `precursor.py` | Checks footprints before every sharp move over six months, and the reverse "strong flow → what next" | Binance USDT-M 1m candles with taker buy volume |

**Instruments:** BTC, ETH, SOL, XRP, DOGE, BNB (crypto perpetuals) and NVDAUSDT, a Bybit perpetual tracking the NVIDIA stock price.

**Stack:** Python 3, asyncio, aiohttp (WebSocket and HTTP), Telegram Bot API, CSV and JSON for the journal and state, standard library for statistics. No paid data or exchange API keys were used.

## Stage 1: live experiment on Bybit

Over two days the bot collected 627 large-trade signals and 1,140 large-order signals. Both groups got the "no edge" verdict: no better than a random entry, and negative after fees.

### Method

- **Wall**: the largest limit order within ±1.5% of the price. Conditions: size above the per-coin threshold (e.g. $3M for BTC), 10+ times larger than the usual level nearby, no closer than 0.1% to the price, stood for at least 45 seconds.
- **Trade**: market orders in one direction with gaps under 60 seconds, merged into a series with total volume. Threshold from $80K (BNB) to $500K (BTC).
- For each signal the bot opens a **virtual position** in the large player's direction and measures the result after 5, 15 and 60 minutes. The main measurement is 15 minutes.
- **Fee**: 0.11% per trade (Bybit taker, round trip).
- **"Coin flip"**: a random entry at a random moment roughly every 15 minutes. This is the bar to beat.
- **Verdict** "smart money is visible" is given if the mean result after fees is above zero even accounting for error (95%).

### Results

Period: Dec 5 11:20 – Dec 6 16:10 Seoul time, crypto. Result after 15 minutes, fees deducted.

| Group | Signals | Positive | Coin flip | Mean result | Following buyers | Following sellers | Trend-neutral | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Large trades | 627 | 39% | 43% | −0.16% | −0.37% (299) | +0.02% (328) | −0.17% | no edge |
| Large orders | 1,140 | 41% | 43% | −0.12% | −0.20% (573) | −0.04% (567) | −0.12% | no edge |

Size does not help:

| Series volume | Signals | Positive | Mean result |
| --- | --- | --- | --- |
| under $1M | 345 | 40% | −0.15% |
| $1–5M | 208 | 36% | −0.21% |
| $5M and more | 74 | 42% | −0.08% |

What is behind the numbers:

- **Walls almost never get filled.** Of 1,172 walls, 1,169 were pulled before the price reached them, even though all stood for 45+ seconds. Visible large orders are mostly market-maker quotes that move with the price.
- **It is not the trend.** On Saturday, during the market drop, sells won, but on the second day, a separate period, both sides were negative: trades ≈ −0.11% and −0.34%, orders ≈ −0.17% and −0.14%.
- **After a large market trade the price more often pulls back slightly.** Before fees, the result of following the large player is about −0.05%.
- **Searching through slices found nothing.** The journal was sliced by 9 features (36 slices). The only candidate, "against large buys" at +0.14% (305 signals), failed the two-sided check: "against large sells" gave −0.24%, so it was the trend again.
- **Series of $20M and more** (11 signals) looked promising: after 15 minutes before fees, +0.68% for sells and +1.13% for buys. But 9 of 11 fell into one three-hour drop, and entering on the first order of a series looks into the future. So this result is excluded from the conclusions.
- **No data on stocks.** NVDAUSDT gave 7 signals while the US exchange was closed and none while it was open (the experiment fell on a weekend).

## Method errors and their fixes

Ten errors that distorted the result were found along the way. Half of them systematically favoured the hypothesis, so without the fixes the conclusion would have been a false positive.

| # | Problem | How it showed up | Fix |
| --- | --- | --- | --- |
| 1 | Settings not applied | Comments in `.env` broke values; on a repeated key the first one won; the VS Code terminal injected stale variables | `.env` is parsed line by line, the last value wins, the file overrides terminal variables |
| 2 | "Wall" right at the price | An order at 0.00% from the price, filled in 8 seconds, was counted twice: as a wall and as an opposing trade | Wall no closer than 0.1% to the price |
| 3 | Flickering orders | A market-maker robot on NVDA re-placed a $540–670K order every 2–26 seconds, and every re-placement became a signal | A wall counts only after standing for 45 seconds |
| 4 | Too favourable entry price | The order book updates later than the trade feed: the bot "sold" at 51,577 while the player sold at 51,547–51,567 | Entry no better than the trade's own price |
| 5 | Largest orders dropped out | Trades of $3.84M and $2.21M were marked "series continuation", and the first $500K order went into the stats | A series is one signal with total volume |
| 6 | Sleeping laptop | After sleep, all overdue measurements used the morning price; in 22 of 25 results the 15 and 60 minute values matched to the cent | A position is discarded if its measurement is more than 2 minutes late; open positions are saved to disk |
| 7 | Frozen market | A stock perpetual barely trades while the US exchange is closed | Pause if the price has not changed for 10 minutes or the book is not updating |
| 8 | Trend looked like success | During the market drop any sell won, during the rebound any buy | Results split into buyers and sellers, plus a "trend-neutral" figure |
| 9 | Look-ahead | That a series will grow to $20M is known only at its end, while entry was counted from the first order | Such results excluded from the conclusions |
| 10 | Double counting and momentum | One move on BTC and ETH was counted as two events; flow during an ongoing crash looked like a prediction | Unique events and a separate "quiet before the move" check |

## Stage 2: anatomy of the BTC crash on December 4–5

Before the largest BTC drop (−18.6% in 9.5 hours) there was no hidden seller at the top: absorption there was the lowest of the period, and the drop started right after public news came out.

**Data:** 27.4M Binance BTCUSDT futures trades, Friday Dec 4 00:00 – Saturday Dec 5 12:00 Seoul time, plus 12 hours after. Bybit archives for those days were not yet published at the time of the check.

**Method:** all local tops and bottoms were found (price not exceeded for ±90 minutes). For a top, market buys within ±0.1% of it over the 60 minutes before the reversal were counted; for a bottom, market sells. That is the volume "absorbed" by the opposing player. A typical extreme is $12.3M.

| Time (Seoul) | Point | Price | Absorbed | × typical | 4 h later |
| --- | --- | --- | --- | --- | --- |
| Dec 4 01:05 | top | 55,029 | $20.6M | 1.7 | −6.82% |
| Dec 4 17:30 | bottom | 50,078 | $37.0M | 3.0 | +4.31% |
| Dec 4 19:08 | bottom | 50,358 | $39.1M | 3.2 | +3.65% |
| Dec 4 22:30 | top before the crash | 52,775 | $5.4M | 0.4 | −4.29% |
| Dec 5 08:09 | crash bottom | 41,690 | $2.0M | 0.2 | +5.24% |

What the analysis showed:

- **The crash started at 22:41 Seoul time, 8:41 in New York.** The US jobs report came out at 8:30. Analysts linked the drop to [weak payroll data and revisions of earlier figures](https://theblock.co/news/markets/2026-12-04-bitcoin-falls-under-49000-first-time-february-2024-liquidations-near-1-billion-450679). Liquidations accelerated it: [the first trade below $50,000 on Bitstamp happened at 18:00 UTC](https://steamdb.com/en/crypto/bitcoin-below-50000-record-losses), for the first time since August 2024.
- **The top before the crash was the quietest point of the period (×0.4).** The market froze ahead of the report. Nobody was selling in advance.
- **Absorption was strongest at the bottom near $50,000 (×3.0 and ×3.2).** Someone was buying heavily and held the level for about 5 hours: the price bounced to 52,775. Then the news broke the level.
- **Background:** the day before, [BTC fell 13.66%](https://cryptonews.net/news/bitcoin/33844623/), its biggest drop since the FTX collapse, amid fears around quantum computers.

Conclusion for the episode: the "smart wallet sells at the top in advance" scenario was not confirmed. The sharp move was caused by scheduled public news whose content nobody knew before publication.

## Stage 3: six months of history

Over six months, trade flow before sharp moves pointed their way more often (64%, p = 0.01), but that is the momentum of a move already under way. With a quiet price before the move it guessed 56% (p = 0.62), and as a forecast it gave 99% false alarms.

**Data:** Binance BTCUSDT and ETHUSDT futures 1m candles over 188 days (June – December 2026) with taker buy volume.

**Method:**

- **Sharp move**: a price change of 2.5% or more within 60 minutes. 94 such moves were found (BTC 33, ETH 61), 70 of them unique: a move on BTC and ETH in the same minute counts as one event.
- **Window before the move**: 120 minutes, ending 15 minutes before the start so as not to include the move itself.
- **Flow**: market buys minus market sells in that window, in sigmas relative to the previous 7 days.
- **Hidden player**: flow minus price change: strong buying with a flat price means a hidden seller.
- **Scheduled news**: the move started on a weekday within 10 minutes of 8:30, 10:00 or 14:00 New York time (data releases and Fed decisions).
- **Control**: 2,820 random moments.

### Is there a footprint before sharp moves

| Group | Events | Flow guessed direction | p | Hidden player guessed | p |
| --- | --- | --- | --- | --- | --- |
| All sharp moves | 94 | 64% | 0.01 | 48% | 0.76 |
| During scheduled news | 15 | 53% | 1.00 | 20% | 0.04 |
| Unscheduled | 79 | 66% | 0.01 | 53% | 0.65 |
| Flow stronger than 2σ | 10 | 100% | < 0.01 | 0% (of 5) | 0.06 |
| Unique events | 70 | 61% | 0.07 | 49% | 0.90 |
| **Unscheduled, quiet before the move** | **36** | **56%** | **0.62** | **58%** | **0.41** |
| Random moments (control) | 2,820 | 50% | — | 46% | — |

### Is it worth following strong flow

The reverse check answers a trader's question: "I see strong flow — will there be a move?". Every 15 minutes the flow over the last 2 hours was computed. With flow stronger than 2σ: enter in its direction, exit after an hour, 0.11% fee deducted.

| Signal | Signals | Positive | Mean result | Sharp move after |
| --- | --- | --- | --- | --- |
| Flow stronger than 2σ | 730 | 38% | −0.06% | 1% (normally 0.5%) |
| Flow stronger than 3σ | 234 | 40% | 0.00% | 1% |
| Strong flow with a quiet price | 92 | 32% | −0.11% | 2% |

What it means:

- **"10 out of 10" is 10 cases out of 730.** Strong flow does occur before sharp moves, but in 99% of cases nothing sharp happens after strong flow.
- **Before fees the edge is no more than 0.1%.** The 0.11% fee eats it completely.
- **The most striking "precursor" turned out to be a continuation.** On December 3 the −10σ flow came during an already ongoing wave of the crash, not on a quiet market before it.
- **No footprints before Huang's return.** On November 23 BTC rose 5.17% and ETH 6.78%, while the flow 2 hours earlier was −0.1σ and +0.1σ. The time rule wrongly classified this event as scheduled: the announcement fell into the window around 8:30 New York time.
- **I do not count the "hidden player" row for scheduled news (20%, p = 0.04) as a finding.** There are only 15 events and more than 10 groups were checked: such a result could easily appear by chance.

## Stage 4: testing the Smart Money Concepts strategy (BOS/CHoCH)

After the first three stages, a friend suggested SMC, a strategy popular with traders: trade breaks of market structure on the 1h chart. BOS is a break in the direction of the current trend, CHoCH is a break against it, i.e. a reversal. Entry is on the retest of the broken level.

**Rules** were fixed before testing and not tuned:

- a swing high or low is a candle with no higher or lower candle for 3 candles on each side; it becomes visible only 3 hours later;
- a break is an hourly close beyond the last swing high or low;
- entry is a limit order at the broken level, if the price comes back to it within 24 hours;
- stop behind the pullback before the break, target 2R, stop to breakeven after +1R, market exit after 48 hours;
- fee 0.11% per trade; if both stop and target are touched in the same hour, the stop counts.

**Data.** Binance USDT-M 1m candles over one year (December 2025 – December 2026). Ideas were tested on BTC, ETH and SOL. BNB, XRP, DOGE and the previous year (December 2024 – December 2025) were left untouched until the final checks. Control: random entries with stops of the same size and the same exit rules.

### Baseline

852 trades, 29% positive, **−0.11% per trade** after fees (±0.15). Random entries with the same stops give −0.11%. The strategy is indistinguishable from a coin flip. A retest happens in about 80% of breaks.

### Tests with predictions written before running

From here on, each test was first written into the journal: why it is needed, what result is expected, what counts as success and what will be done afterwards. Only then was it run. That way you cannot decide after the fact that the result "was expected all along".

| Test | Result | Verdict |
| --- | --- | --- |
| 1. 4h trend filter | 34% fewer trades, no better result. Random entries simply following the 4h trend did no worse than the strategy | ❌ |
| 2. "Stop hunting" | After a stop-out, price reaches the target in 29% of cases, for random stops in 31%. It returns to entry in 71% and 69%: ordinary noise | No effect |
| 3. Cancel the setup if price moved 1R before the retest | Late retests are no worse than the rest (−0.03R and −0.01R) | ❌ |
| 4. Enter right on the BOS break, new coins BNB/XRP/DOGE | **+0.23% per trade (±0.20) after fees**, positive in both halves of the year and on all three coins | ✅ |
| 5. Same on the previous year, 6 coins | +0.03% per trade (±0.15): zero after fees | Not confirmed |
| 6. Filters: liquidity sweep / strong breakout / FVG | Against their own control +0.07R / +0.18R / −0.06R. None passed the threshold corrected for three attempts | ❌ |
| 7. "Strong breakout" on clean data | New coins +0.00R, previous year +0.04R, the sign flips between halves of the year | ❌ |

The only test that passed its own criterion (4) did not repeat on a different year (5). The best of three filters (6) vanished on data it was not selected on (7). This is a clear example of the multiple comparisons trap: out of several variants, one almost always looks like it works by chance.

### Traps found along the way

- **Look-ahead.** The first comparison of breaks "with retest" and "without" used information that only becomes known 24 hours later. The error was exposed by a run on a random market, where no effect can exist.
- **Adverse selection on the retest.** A real break often runs away without coming back, while a false one returns and fills the limit order.
- **Trend posing as a pattern.** A trend filter needs its own control, random entries in the same trend. Otherwise the trend's merit is easily credited to the pattern.
- **Stop size as a hidden cause.** The "liquidity sweep" filter selects trades with a wider stop, and those have a better result in R by themselves: the fee is smaller in R, and the "stop first" rule triggers less often. On a random market this filter showed +0.23R. The fix is to compare each group with its own control that has the same stops.
- **Fees in R.** At first R was computed before fees, which is about 0.05R per trade. The error was found at test 5 and fixed in all scripts.
- **Multiple comparisons.** Three filters means three attempts, hence a 98.3% threshold instead of 95%, and the best variant is only a candidate until checked on held-out data.

### Live check

Since December 6 the strategy has been running in the bot on a paper account: $1,000, 1% risk per trade, 7 Bybit pairs. The first trades closed positive, but conclusions are only possible after ~100 trades. Based on history, the expectation is about zero before fees and about −0.1R after.

### Stage conclusion

The public SMC rules on the 1h chart give no edge after fees in any of the seven variants. It is the same conclusion as in the first part: what everyone can see, the market has already priced in. All predictions, including the ones that failed, are in the [experiment journal](journal.md).

## Conclusions

Three independent checks gave one answer: based on public market data, the "follow large volume" strategy in BTC and ETH loses money.

1. **Visible walls are decoration.** 1,169 of 1,172 were pulled before the price arrived. Following them is the same as following nothing, and the result equals the fee with a minus sign.
2. **Large market trades do not predict direction.** After them the price more often pulls back slightly, and this does not change with trade size.
3. **Sharp moves are often caused by public news.** The December 4–5 crash started from the quietest top 11 minutes after the US jobs report. Nobody knew its content in advance.
4. **Flow before moves is momentum, not knowledge.** When the market was flat before a move, flow guessed its direction no better than a coin. The "someone quietly builds a position in advance" scenario is not visible in the data.
5. **Fees are the main filter.** Even where something is statistically present, the edge does not exceed 0.1% before fees and is fully eaten by them.

This does not mean informed players do not exist. It means their footprints are either hidden (split orders, several exchanges, OTC trades), too weak, or taken by fast robots before a bot on a laptop can react.

**Stage 4 reached the same conclusion from a different direction.** The popular Smart Money Concepts strategy, built on chart structure rather than volume, also gave no edge after fees. The only finding (entering right on the BOS break) held on new coins but not on a different year.

## Limitations and open questions

The conclusions concern BTC and ETH and the forms of the signal that were tested. Scope of the check:

- **The live stage is short.** Two days, both in an unusual market: crash, rebound, liquidations. Signals within one move depend on each other, so the real sample strength is smaller than 1,800.
- **One exchange live.** The bot watched only Bybit, history came from Binance. A large player can spread volume across many exchanges.
- **No order book history.** Iceberg orders are not directly visible: the hidden player was judged by trades, not orders.
- **Few events.** 70 unique sharp moves in six months is statistics, but small. Many slices were checked, so individual "significant" rows may be random.
- **5–60 minute horizons.** Effects over hours and days were not tested.
- **Scheduled news defined by time.** The rule failed at least once: NVIDIA's unscheduled announcement on November 23 was classified as scheduled.
- **Taker fee.** Execution with limit orders is cheaper, but then the entry is not guaranteed.

**Still open:**

- [ ] NVDAUSDT during US market hours: not a single signal because of the weekend
- [ ] Exchange agreement: large flow on Bybit and Binance at the same time
- [ ] Unscheduled news with an exact publication time: is there anything unusual in the hour before

## Skills and technologies

| Area | What was used in the project |
| --- | --- |
| Real-time data | Python asyncio, aiohttp, Bybit v5 WebSocket: order book (snapshots and deltas), trade feed, reconnection, stale-feed detection |
| Integrations | Telegram Bot API: signals, `/stats` and `/status` commands, daily summary |
| State storage | CSV journals with automatic rotation on format change, open positions saved to JSON to survive restarts |
| Historical data | Bybit and Binance archives: tens of millions of trades, six months of 1m candles, different time and file formats |
| Statistics | Control group, 95% confidence interval, binomial test, z-scores, reverse check (P(signal before event) vs P(event after signal)) |
| Backtest hygiene | Look-ahead, double counting, trend as a false signal, multiple comparisons, separating idea search from idea testing |
| Working with AI | Development in pair with an AI assistant: setting tasks, checking results on real data, finding errors in logs |

## Sources

- [NVIDIA press release on reinstating Jensen Huang (SEC, Form 8-K)](https://www.sec.gov/Archives/edgar/data/0001045810/000104581026000090/nov23pressrelease.htm)
- [CNN: Nvidia shares soar more than 30% after Huang reinstated as CEO](https://www.cnn.com/2026/11/23/markets/us-stocks-rebound-intl)
- [The Block: Bitcoin falls under $49,000 for the first time since February 2024](https://theblock.co/news/markets/2026-12-04-bitcoin-falls-under-49000-first-time-february-2024-liquidations-near-1-billion-450679)
- [Bitcoin below $50,000: record losses (Bitstamp timeline)](https://steamdb.com/en/crypto/bitcoin-below-50000-record-losses)
- [Crypto Briefing via cryptonews.net: Bitcoin falls 13.66%, its biggest one-day drop since FTX](https://cryptonews.net/news/bitcoin/33844623/)
- Data: [Bybit public trading data](https://public.bybit.com/trading/), [Binance Data Vision](https://data.binance.vision)
