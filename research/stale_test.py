"""
Test 3: cancelling a stale setup.

QUESTION: if after a break the price ran far in the trade direction and then still came back
to the level (retest), are we entering on an "old" level the market has already forgotten?

RULE (written in the journal before the run): the setup is removed if before the retest the price
moved from the broken level in the trade direction by 1R (main variant) or to the 2R target (backup).
R is the distance from the level to the stop. The breakout candle counts too.

SUCCESS: cancelled setups are on average worse than the rest (negative in R),
and without them the total is better in both halves of the year.

    python research/stale_test.py                       # BTC, ETH, SOL over one year (data from the same cache)
"""
import math
import statistics

import smc_backtest as sb

a = sb.a
VARIANTS = (1.0, 2.0)          # 1R is the main variant, 2R the backup


def mean_ci(xs):
    if len(xs) < 2:
        return (xs[0] if xs else 0.0), float("inf")
    return statistics.mean(xs), 1.96 * statistics.stdev(xs) / math.sqrt(len(xs))


def r_line(name, g):
    if not g:
        return f"{name}: no trades"
    m, ci = mean_ci([x["r"] for x in g])
    win = sum(x["r"] > 0 for x in g) / len(g) * 100
    v = "✅ positive" if m - ci > 0 else ("❌ negative" if m + ci < 0 else "≈ zero")
    return f"{name}: {len(g)} trades · positive {win:.0f}% · mean {m:+.2f}R (±{ci:.2f}) · {v}"


def main():
    base, ruled = [], {x: [] for x in VARIANTS}
    for sym in [s.strip().upper() for s in a.symbols.split(",") if s.strip()]:
        print(f"{sym}: loading {len(sb.days)} days…")
        bars = sb.hourly(sym)
        if len(bars) < 500:
            print("  not enough data, skipping"); continue
        b = sb.backtest(sym, bars)
        base += b
        msg = [f"without the rule {len(b)}"]
        for x in VARIANTS:
            t = sb.backtest(sym, bars, cancel_r=x)
            ruled[x] += t
            msg.append(f"cancelling at {x:g}R {len(t)}")
        print("  trades: " + ", ".join(msg))
    if not base:
        raise SystemExit("No trades.")

    base.sort(key=lambda x: x["t"])
    mid = base[len(base) // 2]["t"]
    halves = (("first half", lambda x: x["t"] < mid), ("second half", lambda x: x["t"] >= mid))

    print(f"\n=== Test 3: cancelling a stale setup · target {a.target:g}R, exit after {a.maxhold} h ===\n")
    print(r_line("Without the rule (as now)", base))
    for n, f in halves:
        print(r_line(f"  {n}", [x for x in base if f(x)]))
    late = [x["mfe"] for x in base]
    print(f"\nHow far price moved before the retest: median {statistics.median(late):.2f}R, "
          f"≥1R — {sum(v >= 1 for v in late) / len(late) * 100:.0f}% of trades, "
          f"≥2R — {sum(v >= 2 for v in late) / len(late) * 100:.0f}%")

    for x in VARIANTS:
        tag = "main" if x == VARIANTS[0] else "backup"
        print(f"\n--- Cancel if price moved {x:g}R before the retest ({tag} variant) ---")
        gone = [t for t in base if t["mfe"] >= x]
        kept = [t for t in base if t["mfe"] < x]
        print(r_line("Trades the rule would cancel", gone))
        print(r_line("Remaining trades", kept))
        new = sorted(ruled[x], key=lambda t: t["t"])
        print(r_line("Strategy with the rule (fully recomputed)", new))
        ok_halves = True
        for n, f in halves:
            nb = [t for t in base if f(t)]
            nn = [t for t in new if f(t)]
            d = (statistics.mean(t["r"] for t in nn) if nn else 0) - (statistics.mean(t["r"] for t in nb) if nb else 0)
            ok_halves &= d > 0
            print(f"  {n}: {statistics.mean(t['r'] for t in nn) if nn else 0:+.2f}R vs {statistics.mean(t['r'] for t in nb):+.2f}R without the rule ({d:+.2f}R)")
        mg, cg = mean_ci([t["r"] for t in gone]) if gone else (0.0, float("inf"))
        worse = bool(gone) and mg + cg < 0
        if worse and ok_halves:
            v = "✅ Success per the criterion: cancelled setups are negative beyond the error, and the rule is better in both halves"
        elif ok_halves:
            v = "≈ Slightly better with the rule in both halves, but cancelled trades are not worse beyond the error — effect not proven"
        else:
            v = "❌ Criterion not met: the rule does not improve the result consistently"
        print(v)

    print("\nHow to read:")
    print("  • The decision is based on the main variant (1R). Two variants = two attempts, so success")
    print("    of the backup (2R) alone is a reason to check it on BNB/XRP/DOGE, not to adopt it right away.")
    print("  • \"Fully recomputed\" is more honest than just dropping trades: while the bot is not in a trade,")
    print("    it can take the next setup.")
    print("  • Trades overlap in time, the real error is larger than shown.")


if __name__ == "__main__":
    main()
