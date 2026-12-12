"""
Test 6: SMC filters, one at a time against a control.

Same strategy as in the bot: BOS/CHoCH, 1h, entry on the retest, 2R target, breakeven at 1R, 48 h.
A filter does not change the entry rules, it only keeps part of the trades. So the honest question is:
are trades WITH the feature better than trades WITHOUT it?

FILTERS (definitions written in the journal before the run, must not be changed):
  sweep    — liquidity sweep: the pullback before the break went beyond the previous swing low/high.
  strength — strong breakout: the breakout candle's range ≥ 1.5× the median of the previous 24 hours,
             body ≥ 60% of the range and in the break direction.
  fvg      — imbalance: the breakout candle (or the one before) has a gap with the candle two bars earlier.

IMPORTANT: the features are linked to stop size (a "liquidity sweep" means a deeper pullback → a wider stop).
And the result depends on stop size by itself: the fee is smaller in R, the "stop first" rule
triggers less often. On a random market this gives a filter a false "plus". So each group
is compared with ITS OWN control, random entries with the same stops, and we look at
"edge" = group result − its control result.

SUCCESS (the same for all three):
  the edge of trades with the feature is larger than of trades without it, in both halves of the year,
  and the difference exceeds the error corrected for three attempts (98.3% interval instead of 95%).
  Then a check on clean data (BNB/XRP/DOGE and the previous year), and only after that into the bot.

R and % are after fees.

    python research/filters_test.py --filter sweep
    python research/filters_test.py --filter strength
    python research/filters_test.py --filter fvg
    python research/filters_test.py --filter sweep --symbols BNBUSDT,XRPUSDT,DOGEUSDT      # check on clean data
"""
import argparse
import math
import statistics
import sys

fp = argparse.ArgumentParser(add_help=False)
fp.add_argument("--filter", required=True, choices=["sweep", "strength", "fvg"])
f_args, rest = fp.parse_known_args()
sys.argv = [sys.argv[0]] + rest

import smc_backtest as sb

a = sb.a
Z = 2.39          # 98.3% — correction for three filters (Bonferroni: 5% / 3)
NAMES = {"sweep": "liquidity sweep", "strength": "strong breakout", "fvg": "imbalance (FVG)"}


def stats(g):
    xs = [x["r"] for x in g]
    if len(xs) < 2:
        return (xs[0] if xs else 0.0), float("inf"), len(xs)
    return statistics.mean(xs), statistics.stdev(xs), len(xs)


def r_line(name, g):
    if not g:
        return f"{name}: no trades"
    m, sd, n = stats(g)
    pm = statistics.mean(x["pct"] for x in g)
    win = sum(x["pct"] > 0 for x in g) / n * 100
    return f"{name}: {n} trades · positive {win:.0f}% · {m:+.2f}R (±{Z * sd / math.sqrt(n):.2f}) · {pm:+.3f}% per trade"


def diff(g1, g2):
    m1, s1, n1 = stats(g1)
    m2, s2, n2 = stats(g2)
    if n1 < 2 or n2 < 2:
        return m1 - m2, float("inf")
    return m1 - m2, Z * math.sqrt(s1 ** 2 / n1 + s2 ** 2 / n2)


def main():
    key = f_args.filter
    trades, ctrl_yes, ctrl_no = [], [], []
    for sym in [s.strip().upper() for s in a.symbols.split(",") if s.strip()]:
        print(f"{sym}: loading {len(sb.days)} days…")
        bars = sb.hourly(sym)
        if len(bars) < 500:
            print("  not enough data, skipping"); continue
        t = sb.backtest(sym, bars)
        for grp in (True, False):
            g = [x for x in t if x["feat"][key] == grp]
            if g:
                c = sb.control(sym, bars, [x["risk_pct"] for x in g], len(g) * 20)
                (ctrl_yes if grp else ctrl_no).extend(c)
                for x in g:                       # control on the same coin with the same stops
                    x["ctrl"] = statistics.mean(y["r"] for y in c)
        trades += t
        print(f"  trades: {len(t)}, with feature \"{NAMES[key]}\": {sum(x['feat'][key] for x in t)}")
    if not trades:
        raise SystemExit("No trades.")
    trades.sort(key=lambda x: x["t"])
    mid = trades[len(trades) // 2]["t"]

    yes = [x for x in trades if x["feat"][key]]
    no = [x for x in trades if not x["feat"][key]]
    print(f"\n=== Test 6: filter \"{NAMES[key]}\" · {a.symbols} · {a.days} days · R and % after fees ===\n")
    print(r_line("All trades (as in the bot now)", trades))
    print(r_line("  With the feature", yes))
    print(r_line("  Without the feature", no))
    for kind in ("BOS", "CHoCH"):
        print(r_line(f"  {kind} with the feature", [x for x in yes if x["kind"] == kind]))

    print(r_line("\nControl for trades with the feature (random, same stops)", ctrl_yes))
    print(r_line("Control for trades without the feature", ctrl_no))

    edge = lambda g: [{"r": x["r"] - x["ctrl"]} for x in g]     # result minus its own control
    ey, en = edge(yes), edge(no)
    print(f"\nEdge over own control: with the feature {stats(ey)[0]:+.2f}R, without {stats(en)[0]:+.2f}R")
    d, m = diff(ey, en)
    print(f"With the feature better than without by {d:+.2f}R (error ±{m:.2f}R, 98.3% interval)")
    ok_halves = True
    for name, f in (("first half", lambda x: x["t"] < mid), ("second half", lambda x: x["t"] >= mid)):
        y = edge([x for x in yes if f(x)])
        n = edge([x for x in no if f(x)])
        dh = (stats(y)[0] - stats(n)[0]) if y and n else 0
        ok_halves &= dh > 0
        print(f"  {name}: with {stats(y)[0]:+.2f}R ({len(y)}), without {stats(n)[0]:+.2f}R ({len(n)}) → {dh:+.2f}R")

    if d - m > 0 and ok_halves:
        print("\n✅ Criterion met. Next step: a check on clean data:")
        print(f"   python research/filters_test.py --filter {key} --symbols BNBUSDT,XRPUSDT,DOGEUSDT")
        print(f"   python research/filters_test.py --filter {key} --symbols BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,XRPUSDT,DOGEUSDT --end 2025-12-06")
    elif d > 0 and ok_halves:
        print("\n≈ Better with the feature in both halves, but the difference is within the error — not proven.")
    else:
        print("\n❌ Criterion not met: the feature does not separate good trades from bad ones.")
    print("\n⚠️ Trades overlap in time, the real error is larger than the ± shown.")


if __name__ == "__main__":
    main()
