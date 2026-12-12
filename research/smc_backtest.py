"""
Backtest of the BOS / CHoCH strategy with entry on the retest (Smart Money Concepts).

RULES (fixed BEFORE testing, not tuned):
  • 1-hour timeframe (built from Binance USDT-M 1-minute candles).
  • Swing high/low — a candle with no higher/lower candle for SWING candles on each side.
    It is confirmed only after SWING hours → in real time it cannot be seen earlier.
  • Break — an hourly CLOSE beyond the last confirmed swing high (up) or swing low (down).
    In the direction of the current structure it is a BOS (continuation), against it a CHoCH (reversal).
  • Entry — a limit order at the broken level, if the price comes back to it (retest) within RETEST hours
    and goes beyond the level by at least 0.05% (so that mere "touches" do not count as fills).
  • Stop — behind the last swing low (for a long) / swing high (for a short) before the break.
  • Target — TARGET × risk. After +1 risk the stop moves to breakeven. After MAXHOLD hours, market exit.
  • If both stop and target are touched in the same candle, the stop is assumed first (conservative).
  • Fee 0.11% per trade.

CONTROL: random entries at random times and directions with the same stops/targets/rules.

    python research/smc_backtest.py                                  # BTC, ETH, SOL over one year
    python research/smc_backtest.py --symbols BTCUSDT --days 180
"""
import argparse
import csv
import io
import math
import os
import random
import statistics
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
ap = argparse.ArgumentParser()
ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
ap.add_argument("--days", type=int, default=365)
ap.add_argument("--end", default="", help="last UTC day, YYYY-MM-DD (default: the day before yesterday)")
ap.add_argument("--swing", type=int, default=3)
ap.add_argument("--retest", type=int, default=24)
ap.add_argument("--target", type=float, default=2.0)
ap.add_argument("--maxhold", type=int, default=48)
ap.add_argument("--fee", type=float, default=0.11)
ap.add_argument("--cache", default=os.path.join("history", "klines"))
a = ap.parse_known_args()[0]      # parse_known_args: the file can be imported from other scripts

end_day = (datetime.strptime(a.end, "%Y-%m-%d") if a.end else datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=2)).date()
days = [(end_day - timedelta(days=i)).isoformat() for i in range(a.days)][::-1]


# ---------- data ----------
def fetch_day(sym, day):
    os.makedirs(a.cache, exist_ok=True)
    path = os.path.join(a.cache, f"{sym}-1m-{day}.zip")
    if not os.path.exists(path):
        url = f"https://data.binance.vision/data/futures/um/daily/klines/{sym}/1m/{sym}-1m-{day}.zip"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                open(path, "wb").write(r.read())
        except Exception as e:
            print(f"  ! {sym} {day}: {e}")
            return []
    out = []
    with zipfile.ZipFile(path) as z, z.open(z.namelist()[0]) as raw:
        for row in csv.reader(io.TextIOWrapper(raw, encoding="utf-8")):
            if not row or not row[0][:1].isdigit():
                continue
            t = float(row[0]); t = t / 1e6 if t > 1e14 else t / 1e3
            out.append((int(t), float(row[1]), float(row[2]), float(row[3]), float(row[4])))
    return out


def hourly(sym):
    h = {}
    for d in days:
        for t, o, hi, lo, c in fetch_day(sym, d):
            k = t - t % 3600
            b = h.get(k)
            if b is None:
                h[k] = [k, o, hi, lo, c, t]
            else:
                if t < b[5]:
                    b[1], b[5] = o, t
                b[2] = max(b[2], hi); b[3] = min(b[3], lo)
                b[4] = c        # minutes are in order within a file
    bars = [h[k][:5] for k in sorted(h)]
    return bars                  # [t, open, high, low, close]


# ---------- trade ----------
def simulate(bars, i0, direction, entry, stop, fee=a.fee, mid_bar=True):
    """Position opened in bar i0 at entry (mid_bar=True: inside the bar, so the target does not count in it). Returns (result %, result in R, exit bar, reason)."""
    risk = abs(entry - stop)
    target = entry + direction * a.target * risk
    be_trigger = entry + direction * risk
    sl = stop
    for j in range(i0, min(len(bars), i0 + a.maxhold + 1)):
        _, o, hi, lo, c = bars[j]
        lo_hit = lo <= sl if direction > 0 else hi >= sl
        first = j == i0 and mid_bar
        tp_hit = (hi >= target if direction > 0 else lo <= target) and not first
        if lo_hit:
            exit_p, why = sl, ("breakeven" if sl == entry else "stop")
        elif tp_hit:
            exit_p, why = target, "target"
        else:
            if (hi >= be_trigger if direction > 0 else lo <= be_trigger) and not first:
                sl = entry
            continue
        pct = (exit_p - entry) / entry * 100 * direction - fee
        return pct, pct / (risk / entry * 100), j, why
    j = min(len(bars) - 1, i0 + a.maxhold)
    exit_p = bars[j][4]
    pct = (exit_p - entry) / entry * 100 * direction - fee
    return pct, pct / (risk / entry * 100), j, "time"      # R is after fees (since 08.12)


# ---------- signal search ----------
SETUPS = []      # all breaks, including those without a retest


def new_setup(sym, bars, i, d, level, stop, kind):
    """Break found at the close of hour i. Also computes what would happen with an entry RIGHT on the break."""
    c = bars[i][4]
    j24 = min(len(bars) - 1, i + 24)
    st = {"sym": sym, "t": bars[i][0], "kind": kind, "dir": d, "status": "waiting",
          "move24": (bars[j24][4] - c) / c * 100 * d}
    if i + 1 < len(bars) and (c - stop) * d > 0:
        pct, r, _, _ = simulate(bars, i + 1, d, c, stop, mid_bar=False)
        st["now_pct"], st["now_r"] = pct, r
        st["now_risk"] = abs(c - stop) / c * 100
    SETUPS.append(st)
    return st


def htf_trend_series(bars, hours=4):
    """Higher-timeframe trend (4 h by default) with the same structure logic: the direction of the last break.
    Returns a function trend_at(t_close_1h) -> +1 / −1 / 0 that uses ONLY already closed 4-hour candles."""
    big = {}
    for t, o, hi, lo, c in bars:
        k = t - t % (hours * 3600)
        b = big.get(k)
        if b is None:
            big[k] = [k, o, hi, lo, c]
        else:
            b[2] = max(b[2], hi); b[3] = min(b[3], lo); b[4] = c
    hb = [big[k] for k in sorted(big)]
    S, trend, lh, ll, hbk, lbk = a.swing, 0, None, None, True, True
    marks = []                                     # (close time of the 4h candle, trend after it)
    for i, (t, o, hi, lo, c) in enumerate(hb):
        k = i - S
        if k >= S:
            if all(hb[k][2] > hb[m][2] for m in range(k - S, k + S + 1) if m != k):
                lh, hbk = hb[k][2], False
            if all(hb[k][3] < hb[m][3] for m in range(k - S, k + S + 1) if m != k):
                ll, lbk = hb[k][3], False
        if lh is not None and not hbk and c > lh:
            hbk, trend = True, 1
        elif ll is not None and not lbk and c < ll:
            lbk, trend = True, -1
        marks.append((t + hours * 3600, trend))
    times = [m[0] for m in marks]
    import bisect

    def trend_at(t_close):
        j = bisect.bisect_right(times, t_close) - 1
        return marks[j][1] if j >= 0 else 0
    return trend_at


def features(bars, i, d, from_idx, opp_hist):
    """Breakout features for the filters (test 6). Everything is known at the close of hour i, no future data is used.
    sweep    — liquidity sweep: the pullback before the break (where the stop is) went beyond the previous swing low
               (for a long) / swing high (for a short) confirmed before this pullback.
    strength — strong breakout: the breakout candle's range ≥ 1.5× the median of the previous 24 hours,
               body ≥ 60% of the range and in the break direction.
    fvg      — imbalance (FVG): there is a gap between the breakout candle (or the one before) and the candle two bars earlier."""
    seg = range(from_idx, i + 1)
    if d > 0:
        si = min(seg, key=lambda m: bars[m][3]); ext = bars[si][3]
        prev = [p for k, p in opp_hist if k < si]
        sweep = bool(prev) and ext < prev[-1]
    else:
        si = max(seg, key=lambda m: bars[m][2]); ext = bars[si][2]
        prev = [p for k, p in opp_hist if k < si]
        sweep = bool(prev) and ext > prev[-1]
    _, o, hi, lo, c = bars[i]
    rngs = sorted(b[2] - b[3] for b in bars[max(0, i - 24):i])
    med = rngs[len(rngs) // 2] if rngs else 0
    rng = hi - lo
    strength = med > 0 and rng >= 1.5 * med and abs(c - o) >= 0.6 * rng and (c - o) * d > 0
    fvg = False
    if i >= 3:
        if d > 0:
            fvg = bars[i][3] > bars[i - 2][2] or bars[i - 1][3] > bars[i - 3][2]
        else:
            fvg = bars[i][2] < bars[i - 2][3] or bars[i - 1][2] < bars[i - 3][3]
    return {"sweep": sweep, "strength": bool(strength), "fvg": fvg}


def track_mfe(p, hi, lo):
    """How far (in R) the price moved in the trade direction from the broken level while waiting for the retest."""
    risk = abs(p["level"] - p["stop"])
    move = (hi - p["level"]) if p["dir"] > 0 else (p["level"] - lo)
    p["mfe"] = max(p.get("mfe", 0.0), move / risk)


def backtest(sym, bars, htf=None, cancel_r=None):
    """htf — higher-timeframe trend function; if given, only setups in its direction are taken.
    cancel_r — remove the setup if before the retest the price moved this many R in the trade direction (test 3)."""
    S = a.swing
    trades = []
    last_high = last_low = None          # (index, price) of the last confirmed swing high/low
    high_broken = low_broken = True
    trend = 0                            # +1 up, −1 down, 0 unknown
    pending = None                       # waiting for a retest: dict
    busy_until = -1
    highs_hist, lows_hist = [], []       # all confirmed swing highs/lows (for the "liquidity sweep" filter)
    for i in range(len(bars)):
        t, o, hi, lo, c = bars[i]
        # 1) confirm the extreme from S bars ago (only now is it visible)
        k = i - S
        if k >= S:
            hk, lk = bars[k][2], bars[k][3]
            if all(hk > bars[m][2] for m in range(k - S, k + S + 1) if m != k):
                last_high, high_broken = (k, hk), False
                highs_hist.append((k, hk))
            if all(lk < bars[m][3] for m in range(k - S, k + S + 1) if m != k):
                last_low, low_broken = (k, lk), False
                lows_hist.append((k, lk))
        # 2) wait for the retest of an already found break
        if pending and i > pending["i"]:
            d, lvl = pending["dir"], pending["level"]
            if i - pending["i"] > a.retest or (c < pending["stop"] if d > 0 else c > pending["stop"]):
                pending["setup"]["status"] = "no retest" if i - pending["i"] > a.retest else "broken before retest"
                pending = None                      # no retest in time, or the setup broke
            elif (lo <= lvl * (1 - 0.0005)) if d > 0 else (hi >= lvl * (1 + 0.0005)):
                if i > busy_until:
                    pct, r, j, why = simulate(bars, i, d, lvl, pending["stop"])
                    trades.append({"mfe": pending["mfe"], "feat": pending["feat"], "sym": sym, "t": t, "kind": pending["kind"], "dir": d, "entry": lvl,
                                   "stop": pending["stop"], "risk_pct": abs(lvl - pending["stop"]) / lvl * 100,
                                   "pct": pct, "r": r, "why": why, "hold": j - i})
                    busy_until = j
                    pending["setup"]["status"] = "retest"
                else:
                    pending["setup"]["status"] = "retest (skipped: already in a trade)"
                pending = None
            else:
                track_mfe(pending, hi, lo)
                if cancel_r is not None and pending["mfe"] >= cancel_r:
                    pending["setup"]["status"] = "stale"
                    pending = None
        # 3) break on the hourly close
        if last_high and not high_broken and c > last_high[1]:
            high_broken = True
            kind = "BOS" if trend >= 0 else "CHoCH"
            trend = 1
            stop = min(b[3] for b in bars[last_high[0]:i + 1])      # pullback (HL) between the swing high and the break
            risk = (last_high[1] - stop) / last_high[1] * 100
            if 0.2 <= risk <= 5 and (htf is None or htf(t + 3600) == 1):
                if pending:
                    pending["setup"]["status"] = "replaced by a new break"
                pending = {"i": i, "dir": 1, "level": last_high[1], "stop": stop, "kind": kind,
                           "setup": new_setup(sym, bars, i, 1, last_high[1], stop, kind),
                           "feat": features(bars, i, 1, last_high[0], lows_hist)}
                track_mfe(pending, hi, lo)
                if cancel_r is not None and pending["mfe"] >= cancel_r:
                    pending["setup"]["status"] = "stale"; pending = None
        elif last_low and not low_broken and c < last_low[1]:
            low_broken = True
            kind = "BOS" if trend <= 0 else "CHoCH"
            trend = -1
            stop = max(b[2] for b in bars[last_low[0]:i + 1])
            risk = (stop - last_low[1]) / last_low[1] * 100
            if 0.2 <= risk <= 5 and (htf is None or htf(t + 3600) == -1):
                if pending:
                    pending["setup"]["status"] = "replaced by a new break"
                pending = {"i": i, "dir": -1, "level": last_low[1], "stop": stop, "kind": kind,
                           "setup": new_setup(sym, bars, i, -1, last_low[1], stop, kind),
                           "feat": features(bars, i, -1, last_low[0], highs_hist)}
                track_mfe(pending, hi, lo)
                if cancel_r is not None and pending["mfe"] >= cancel_r:
                    pending["setup"]["status"] = "stale"; pending = None
    return trades


def control(sym, bars, risks, n, htf=None):
    """Random entries. With htf, only in the direction of the higher-timeframe trend (checks whether the filter alone explains it)."""
    rnd = random.Random(7)
    out = []
    while len(out) < n:
        i = rnd.randrange(50, len(bars) - a.maxhold - 1)
        d = rnd.choice([1, -1])
        if htf is not None and htf(bars[i][0]) != d:
            continue
        entry = bars[i][1]
        rp = rnd.choice(risks) / 100
        stop = entry * (1 - d * rp)
        pct, r, _, why = simulate(bars, i, d, entry, stop, mid_bar=False)
        out.append({"pct": pct, "r": r, "why": why})
    return out


def summarize(name, g):
    if not g:
        return f"{name}: no trades"
    p = [x["pct"] for x in g]
    n, m = len(p), statistics.mean(p)
    marg = 1.96 * statistics.stdev(p) / math.sqrt(n) if n > 1 else float("inf")
    win = sum(x > 0 for x in p) / n * 100
    cum, peak, dd = 0, 0, 0
    for x in p:
        cum += x; peak = max(peak, cum); dd = min(dd, cum - peak)
    rtxt = f" · {statistics.mean(x['r'] for x in g):+.2f}R" if all("r" in x for x in g) else ""
    verdict = "✅ positive beyond error" if m - marg > 0 else ("❌ negative beyond error" if m + marg < 0 else "≈ indistinguishable from zero")
    return (f"{name}: {n} trades · positive {win:.0f}% · mean {m:+.3f}% (±{marg:.3f})"
            f"{rtxt} · total {sum(p):+.1f}% · max drawdown {dd:.1f}% · {verdict}")


def main():
    all_trades, all_ctrl = [], []
    f_trades, f_ctrl = [], []
    for sym in [s.strip().upper() for s in a.symbols.split(",") if s.strip()]:
        print(f"{sym}: loading {len(days)} days…")
        bars = hourly(sym)
        if len(bars) < 500:
            print("  not enough data, skipping"); continue
        tr = backtest(sym, bars)
        print(f"  hours: {len(bars)}, trades: {len(tr)}")
        all_trades += tr
        if tr:
            all_ctrl += control(sym, bars, [x["risk_pct"] for x in tr], len(tr) * 20)
        saved = list(SETUPS)
        htf = htf_trend_series(bars, 4)
        ftr = backtest(sym, bars, htf)
        SETUPS[:] = saved                      # the "retest vs immediate" breakdown uses the unfiltered version
        print(f"  with the 4h trend filter: trades {len(ftr)}")
        f_trades += ftr
        if ftr:
            f_ctrl += control(sym, bars, [x["risk_pct"] for x in ftr], len(ftr) * 20, htf)

    if not all_trades:
        raise SystemExit("No trades.")
    all_trades.sort(key=lambda x: x["t"])
    mid = all_trades[len(all_trades) // 2]["t"]

    print(f"\n=== BOS / CHoCH, entry on retest, 1h · target {a.target:g}R, breakeven at 1R, exit after {a.maxhold} h, fee {a.fee}% ===\n")
    rows = [
        ("All trades", all_trades),
        ("  BOS (with trend)", [x for x in all_trades if x["kind"] == "BOS"]),
        ("  CHoCH (reversal)", [x for x in all_trades if x["kind"] == "CHoCH"]),
        ("  longs", [x for x in all_trades if x["dir"] > 0]),
        ("  shorts", [x for x in all_trades if x["dir"] < 0]),
        ("  first half of the period", [x for x in all_trades if x["t"] < mid]),
        ("  second half of the period", [x for x in all_trades if x["t"] >= mid]),
    ]
    for s in sorted({x["sym"] for x in all_trades}):
        rows.append((f"  {s}", [x for x in all_trades if x["sym"] == s]))
    for name, g in rows:
        print(summarize(name, g))
    print(summarize("\nRandom entries with the same stops (control)", all_ctrl))
    diff = statistics.mean(x["pct"] for x in all_trades) - statistics.mean(x["pct"] for x in all_ctrl)
    print(f"Strategy beats random entries by {diff:+.3f}% per trade "
          f"(the control is negative too: fees + the conservative \"stop first\" rule)")

    # ---------- higher-timeframe filter ----------
    print("\n=== With the 4h trend filter: longs only in a rising 4h structure, shorts only in a falling one ===\n")
    if f_trades:
        f_trades.sort(key=lambda x: x["t"])
        fmid = f_trades[len(f_trades) // 2]["t"]
        for name, g in (("All filtered trades", f_trades),
                        ("  BOS", [x for x in f_trades if x["kind"] == "BOS"]),
                        ("  CHoCH", [x for x in f_trades if x["kind"] == "CHoCH"]),
                        ("  first half of the period", [x for x in f_trades if x["t"] < fmid]),
                        ("  second half of the period", [x for x in f_trades if x["t"] >= fmid])):
            print(summarize(name, g))
        print(summarize("Control: random entries IN the 4h trend", f_ctrl))
        print(summarize("For comparison — without the filter (as above)", all_trades))
        d1 = statistics.mean(x["r"] for x in f_trades) - statistics.mean(x["r"] for x in all_trades)
        d2 = statistics.mean(x["r"] for x in f_trades) - statistics.mean(x["r"] for x in f_ctrl)
        print(f"\nThe filter changed the strategy result by {d1:+.2f}R per trade.")
        print(f"The filtered strategy beats random entries in the 4h trend by {d2:+.2f}R.")
        print("How to read: if the filter helped but random entries in the 4h trend do the same,")
        print("it is the 4h trend that works, not the BOS/CHoCH pattern. The pattern is useful only if it beats this control.")
    else:
        print("No filtered trades.")

    # ---------- breakdown: is the retest entry to blame ----------
    print("\n=== Entry on the retest or right on the break? ===")
    print("Both versions are computed honestly (no future knowledge): the same stop, target and breakeven logic.\n")
    for kind in ("BOS", "CHoCH"):
        g = [x for x in SETUPS if x["kind"] == kind and x["status"] != "waiting"]
        if not g:
            continue
        filled = sum(x["status"].startswith("retest") for x in g)
        print(f"{kind}: breaks {len(g)}, a retest happened in {filled / len(g) * 100:.0f}% of cases")
        print("   " + summarize("Entry right on the break", [{"pct": x["now_pct"], "r": x["now_r"]} for x in g if "now_pct" in x]))
        print("   " + summarize("Entry on the retest     ", [x for x in all_trades if x["kind"] == kind]))
        print()
    print("How to read: if the immediate entry is clearly better than the retest, the retest selects the worst cases")
    print("(a real break runs away without coming back, a false one returns and fills the limit order).")
    print("If both versions are near the control, the structure break itself predicts nothing.")
    print("Compare in R (units of risk): the immediate entry has a wider stop, so its gains and losses in % are larger.")
    print("⚠️ Trades overlap in time and depend on the same price path, so the real")
    print("  error is larger than the ± shown. Only large and stable differences matter.")

    why = {}
    for x in all_trades:
        why[x["why"]] = why.get(x["why"], 0) + 1
    print("\nHow trades closed: " + ", ".join(f"{k} {v}" for k, v in sorted(why.items(), key=lambda kv: -kv[1])))
    print(f"Mean risk (distance to stop): {statistics.mean(x['risk_pct'] for x in all_trades):.2f}%")

    with open("smc_trades.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time (Seoul)", "coin", "signal", "side", "entry", "stop", "risk %", "result %", "result R", "exit", "hours"])
        for x in all_trades:
            w.writerow([datetime.fromtimestamp(x["t"], KST).strftime("%Y-%m-%d %H:%M"), x["sym"], x["kind"],
                        "long" if x["dir"] > 0 else "short", x["entry"], round(x["stop"], 6), round(x["risk_pct"], 3),
                        round(x["pct"], 3), round(x["r"], 2), x["why"], x["hold"]])
    print("\nAll trades: smc_trades.csv")
    print("\nHow to read: the strategy works if the mean > 0 beyond the error (✅) in BOTH halves")
    print("of the period and clearly beats random entries. A plus in only one half is overfitting to the past.")


if __name__ == "__main__":
    main()
