"""
Test 2: "stop hunting".

QUESTION: SMC stops sit at obvious places (behind the pullback before the break).
If they are hit deliberately, then after a stop-out the price should more often than usual
turn around and still reach the trade target.

HOW IT IS TESTED (rules written in the journal before the run):
  • Take the strategy's trades (the same as in smc_backtest.py) closed at the original stop.
  • Look at the next 48 hours after the stop (from the next hour, honestly, without knowing
    what happened inside the hour): did the price reach the trade target (2R) and did it return to the entry price.
  • Control: random entries with stops of the same size, also stopped out,
    with the same measurement. A random stop has no "obvious level", so nobody hunts it.
  • The test succeeds if after an SMC stop-out the price reaches the target noticeably more often than for the control
    (difference larger than the error).

    python research/stop_hunt.py                       # BTC, ETH, SOL over one year (data from the same cache)
    python research/stop_hunt.py --symbols BTCUSDT --days 180
"""
import math
import random
import statistics

import smc_backtest as sb

a = sb.a
AFTER = 48          # how many hours to look after the stop


def after_stop(bars, j, d, entry, stop):
    """What happened after the stop in bar j: (reached target, returned to entry, would have been "saved" by a stop 0.25R further)."""
    risk = abs(entry - stop)
    target = entry + d * a.target * risk
    end = min(len(bars), j + 1 + AFTER)
    hit_target = back_to_entry = False
    worst = abs(bars[j][3] - stop) if d > 0 else abs(bars[j][2] - stop)   # how far beyond the stop the price went in the stop bar
    worst_before_target = None
    for k in range(j + 1, end):
        _, o, hi, lo, c = bars[k]
        if d > 0:
            worst = max(worst, stop - lo) if lo < stop else worst
            back_to_entry |= hi >= entry
            if hi >= target:
                hit_target = True
                worst_before_target = worst
                break
        else:
            worst = max(worst, hi - stop) if hi > stop else worst
            back_to_entry |= lo <= entry
            if lo <= target:
                hit_target = True
                worst_before_target = worst
                break
    saved = hit_target and worst_before_target is not None and worst_before_target <= 0.25 * risk
    return hit_target, back_to_entry, saved


def bar_index(bars):
    return {b[0]: i for i, b in enumerate(bars)}


def smc_stopped(bars, trades):
    out = []
    idx = bar_index(bars)
    for x in trades:
        if x["why"] != "stop":
            continue
        i = idx[x["t"]]
        j = i + x["hold"]
        out.append(after_stop(bars, j, x["dir"], x["entry"], x["stop"]) + (x["kind"], x["t"]))
    return out


def control_stopped(bars, risks, n):
    rnd = random.Random(11)
    out, tries = [], 0
    while len(out) < n and tries < n * 50:
        tries += 1
        i = rnd.randrange(50, len(bars) - a.maxhold - AFTER - 2)
        d = rnd.choice([1, -1])
        entry = bars[i][1]
        stop = entry * (1 - d * rnd.choice(risks) / 100)
        _, _, j, why = sb.simulate(bars, i, d, entry, stop, mid_bar=False)
        if why == "stop":
            out.append(after_stop(bars, j, d, entry, stop))
    return out


def share(rows, k):
    n = len(rows)
    p = sum(r[k] for r in rows) / n if n else 0
    return p, n


def line(name, rows):
    if not rows:
        return f"{name}: none"
    pt, n = share(rows, 0)
    pe, _ = share(rows, 1)
    ps, _ = share(rows, 2)
    return (f"{name}: {n} stop-outs · reached target {pt * 100:.0f}% · "
            f"returned to entry {pe * 100:.0f}% · a stop 0.25R further would have \"saved\" {ps * 100:.0f}%")


def diff_ci(p1, n1, p2, n2):
    se = math.sqrt(p1 * (1 - p1) / n1 + p2 * (1 - p2) / n2) if n1 and n2 else float("inf")
    return p1 - p2, 1.96 * se


def main():
    smc, ctrl = [], []
    for sym in [s.strip().upper() for s in a.symbols.split(",") if s.strip()]:
        print(f"{sym}: loading {len(sb.days)} days…")
        bars = sb.hourly(sym)
        if len(bars) < 500:
            print("  not enough data, skipping"); continue
        trades = sb.backtest(sym, bars)
        risks = [x["risk_pct"] for x in trades] or [1.0]
        s = smc_stopped(bars, trades)
        c = control_stopped(bars, risks, len(s) * 20)
        print(f"  trades: {len(trades)}, stopped out: {len(s)}; control: {len(c)}")
        smc += s
        ctrl += c
    if not smc:
        raise SystemExit("No stop-outs.")

    print(f"\n=== Test 2: stop hunting · what happened in the {AFTER} h after a stop-out ===\n")
    print(line("SMC, all", smc))
    print(line("  BOS", [r for r in smc if r[3] == "BOS"]))
    print(line("  CHoCH", [r for r in smc if r[3] == "CHoCH"]))
    smc_sorted = sorted(smc, key=lambda r: r[4])
    mid = smc_sorted[len(smc_sorted) // 2][4]
    print(line("  first half of the period", [r for r in smc if r[4] < mid]))
    print(line("  second half of the period", [r for r in smc if r[4] >= mid]))
    print(line("\nControl: random entries, also stopped out", ctrl))

    p1, n1 = share(smc, 0)
    p2, n2 = share(ctrl, 0)
    dlt, m = diff_ci(p1, n1, p2, n2)
    print(f"\nKey number: after an SMC stop-out the price reaches the target {dlt * 100:+.1f} pp "
          f"{'more often' if dlt >= 0 else 'less often'} than for random ones (error ±{m * 100:.1f} pp)")
    if dlt - m > 0:
        verdict = "✅ The difference exceeds the error: looks like deliberate stop hunting"
    elif dlt + m < 0:
        verdict = "❌ The opposite: after an SMC stop-out the price reaches the target LESS often than random — the stop is hit by a real reversal"
    else:
        verdict = "≈ No difference: SMC stops are hit by ordinary noise, not hunting"
    print(verdict)
    print("\nHow to read:")
    print("  • \"reached target\" is the main criterion from the journal.")
    print("  • \"returned to entry\" and \"a stop 0.25R further\" are for understanding only, not for the decision;")
    print("    the second number is rough: it does not know the price order within an hour.")
    print("  • Trades and stops overlap in time, the real error is larger than shown.")


if __name__ == "__main__":
    main()
