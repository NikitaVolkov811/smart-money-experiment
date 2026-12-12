"""
Were there footprints of "smart money" BEFORE large moves?

For each sharp move (by default ≥ 2.5% within an hour) we look at the window BEFORE it starts
(with a 15 min gap so as not to include the start itself) and compute two features:

  1. Flow   — market buys minus market sells, in "sigmas" relative to normal.
               Hypothesis: whoever knows in advance buys/sells before the move.
  2. Hidden player (absorption) — strong flow while the price stands still.
               Strong buying without a rise = someone is quietly selling → expect a drop.

Then we compare: do these features guess the move direction more often than at random
moments (where guessing ≈ 50%)? Separately: moves that started during scheduled US news
(8:30 / 10:00 / 14:00 New York time on weekdays), and all the others.

    python research/precursor.py                         # BTC and ETH, last 60 days, Binance futures
    python research/precursor.py --symbols BTCUSDT,ETHUSDT,SOLUSDT --days 90 --move 3

Data: 1-minute candles from data.binance.vision (small files, folder history/klines).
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
ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT")
ap.add_argument("--days", type=int, default=60)
ap.add_argument("--end", default="", help="last UTC day, YYYY-MM-DD (default: the day before yesterday)")
ap.add_argument("--move", type=float, default=2.5, help="sharp move = this many %% within --horizon min")
ap.add_argument("--horizon", type=int, default=60)
ap.add_argument("--pre", type=int, default=120, help="window before the move, min")
ap.add_argument("--gap", type=int, default=15, help="gap between the window and the move start, min")
ap.add_argument("--cache", default=os.path.join("history", "klines"))
a = ap.parse_args()

end_day = (datetime.strptime(a.end, "%Y-%m-%d") if a.end else datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=2)).date()
days = [(end_day - timedelta(days=i)).isoformat() for i in range(a.days + 8)][::-1]   # +7 days for the "normal" level


def fetch(sym, day):
    os.makedirs(a.cache, exist_ok=True)
    path = os.path.join(a.cache, f"{sym}-1m-{day}.zip")
    if not os.path.exists(path):
        url = f"https://data.binance.vision/data/futures/um/daily/klines/{sym}/1m/{sym}-1m-{day}.zip"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
            open(path, "wb").write(data)
        except Exception as e:
            print(f"  ! {sym} {day}: {e}")
            return []
    out = []
    with zipfile.ZipFile(path) as z, z.open(z.namelist()[0]) as raw:
        for row in csv.reader(io.TextIOWrapper(raw, encoding="utf-8")):
            if not row or not row[0][:1].isdigit():
                continue
            t = float(row[0]); t = t / 1e6 if t > 1e14 else t / 1e3
            quote, buy_q = float(row[7]), float(row[10])
            out.append((int(t), float(row[2]), float(row[3]), float(row[4]), buy_q - (quote - buy_q), quote))
    return out


# ---------- scheduled US news ----------
def us_offset(d):
    """Hours from UTC to New York: -4 in summer (2nd Sunday of March – 1st Sunday of November), otherwise -5."""
    y = d.year
    mar = datetime(y, 3, 8, tzinfo=timezone.utc); mar += timedelta(days=(6 - mar.weekday()) % 7)
    nov = datetime(y, 11, 1, tzinfo=timezone.utc); nov += timedelta(days=(6 - nov.weekday()) % 7)
    return -4 if mar <= d < nov else -5


def scheduled(ts):
    d = datetime.fromtimestamp(ts, timezone.utc)
    ny = d + timedelta(hours=us_offset(d))
    if ny.weekday() >= 5:
        return False
    m = ny.hour * 60 + ny.minute
    return any(abs(m - x) <= 10 for x in (8 * 60 + 30, 10 * 60, 14 * 60))


def z(x, arr):
    sd = statistics.pstdev(arr) or 1
    return (x - statistics.mean(arr)) / sd


results, controls, scan = [], [], []
for sym in [s.strip().upper() for s in a.symbols.split(",") if s.strip()]:
    print(f"{sym}: loading {len(days)} days of 1m candles…")
    bars = []
    for d in days:
        bars += fetch(sym, d)
    bars.sort()
    if len(bars) < 10000:
        print(f"  not enough data ({len(bars)} min), skipping"); continue
    T = [b[0] for b in bars]; C = [b[3] for b in bars]; F = [b[4] for b in bars]
    n = len(bars)
    cumF = [0.0]
    for f in F:
        cumF.append(cumF[-1] + f)

    def flow(i0, i1):            # sum of flow over minutes [i0, i1)
        return cumF[i1] - cumF[i0]

    def features(i):
        """Features of the window [i-gap-pre, i-gap), normalized by the 7 days before it."""
        e = i - a.gap; s = e - a.pre
        if s - 7 * 1440 < 0:
            return None
        fl = flow(s, e)
        ch = (C[e - 1] - C[s]) / C[s] * 100
        hist_f, hist_c = [], []
        for k in range(s - 7 * 1440, s - a.pre, a.pre // 2):
            hist_f.append(flow(k, k + a.pre)); hist_c.append((C[k + a.pre - 1] - C[k]) / C[k] * 100)
        zf, zc = z(fl, hist_f), z(ch, hist_c)
        return zf, zc, zf - zc          # absorption: flow is stronger than the price moved

    def fwd(i):
        j = min(n - 1, i + a.horizon)
        return (C[j] - C[i]) / C[i] * 100

    # sharp moves: change over horizon min ≥ move; from each cluster take the point with the largest move
    cand, i = [], 7 * 1440 + a.pre + a.gap
    while i < n - a.horizon:
        mv = fwd(i)
        if abs(mv) >= a.move:
            j, best = i, i
            while j < min(n - a.horizon, i + 180):
                if abs(fwd(j)) > abs(fwd(best)) and (fwd(j) > 0) == (mv > 0):
                    best = j
                j += 1
            cand.append(best)
            i = best + 6 * 60            # the next event no earlier than 6 h later
        else:
            i += 1
    for i in cand:
        ft = features(i)
        if ft:
            results.append({"sym": sym, "t": T[i], "move": fwd(i), "sched": scheduled(T[i]), "zf": ft[0], "zc": ft[1], "abs": ft[2]})
    # control: random moments
    rnd = random.Random(42)
    for _ in range(max(300, len(cand) * 30)):
        i = rnd.randrange(7 * 1440 + a.pre + a.gap, n - a.horizon)
        ft = features(i)
        if ft:
            controls.append({"move": fwd(i), "zf": ft[0], "zc": ft[1], "abs": ft[2]})
    print(f"  sharp moves ≥{a.move}% within {a.horizon} min: {len(cand)}")
    # REVERSE check: every time flow is unusually strong, what happened next?
    # The signal uses a window that ends NOW, entry is now (as in real trading).
    i, last = 7 * 1440 + a.pre + 1, -10 ** 9
    while i < n - a.horizon:
        s0 = i - a.pre
        hist_f = [flow(k, k + a.pre) for k in range(s0 - 7 * 1440, s0 - a.pre, a.pre // 2)]
        hist_c = [(C[k + a.pre - 1] - C[k]) / C[k] * 100 for k in range(s0 - 7 * 1440, s0 - a.pre, a.pre // 2)]
        zf = z(flow(s0, i), hist_f)
        zc = z((C[i - 1] - C[s0]) / C[s0] * 100, hist_c)
        if abs(zf) >= 2 and i - last >= a.horizon:
            d = 1 if zf > 0 else -1
            scan.append({"zf": zf, "zc": zc, "ret": fwd(i) * d, "big": abs(fwd(i)) >= a.move})
            last = i
        i += 15

if not results:
    raise SystemExit("No sharp moves found — lower --move or increase --days.")


def hit_flow(r):      # flow before the move in the same direction as the move
    return (r["zf"] > 0) == (r["move"] > 0)


def hit_abs(r):       # hidden seller (abs>0) → drop; hidden buyer (abs<0) → rise
    return (r["abs"] < 0) == (r["move"] > 0)


def pct(xs):
    return sum(xs) / len(xs) * 100 if xs else float("nan")


def binom_p(k, n):    # probability of getting ≥k hits out of n with a fair coin (two-sided)
    if n == 0:
        return 1.0
    m = max(k, n - k)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(m, n + 1)) / 2 ** n)


print(f"\n=== Sharp moves (≥{a.move}% within {a.horizon} min), window before them: {a.pre} min with a {a.gap} min gap ===")
print("Flow σ   — market buys minus sells, in sigmas from normal (+ buying, − selling)")
print("Hidden σ — flow minus price change (+ hidden seller, − hidden buyer)\n")
print(f"{'time (Seoul)':<14}{'coin':<9}{'move':>8}{'news?':>10}{'flow σ':>9}{'hit':>8}{'hidden σ':>11}{'hit':>8}")
for r in sorted(results, key=lambda r: r["t"]):
    print(f"{datetime.fromtimestamp(r['t'], KST).strftime('%d.%m %H:%M'):<14}{r['sym']:<9}{r['move']:>+7.2f}%"
          f"{'scheduled' if r['sched'] else '':>10}{r['zf']:>+9.1f}{'✅' if hit_flow(r) else '❌':>7}"
          f"{r['abs']:>+11.1f}{'✅' if hit_abs(r) else '❌':>7}")

print("\n=== Summary: do the features guess the direction? (coin flip = 50%) ===")
groups = [("All sharp moves", results),
          ("  — during scheduled news", [r for r in results if r["sched"]]),
          ("  — all others", [r for r in results if not r["sched"]]),
          ("  — strong feature only (|σ| ≥ 2)", None)]
# the same event on BTC and ETH is one case, not two
uniq, seen = [], []
for r in sorted(results, key=lambda r: (r["t"], r["sym"] != "BTCUSDT")):
    if not any(abs(r["t"] - t) <= 1800 for t in seen):
        uniq.append(r); seen.append(r["t"])
# "quiet before the move": price barely moved in the window, so it is not the continuation of an ongoing crash
calm = [r for r in uniq if not r["sched"] and abs(r["zc"]) < 1]
groups += [("Unique events (BTC+ETH in the same minute = 1)", uniq),
           ("  — unscheduled, and QUIET before the move (price < 1σ)", calm)]
for name, g in groups:
    if g is None:
        gf = [r for r in results if abs(r["zf"]) >= 2]
        ga = [r for r in results if abs(r["abs"]) >= 2]
        kf, ka = sum(map(hit_flow, gf)), sum(map(hit_abs, ga))
        print(f"{name}: flow {kf}/{len(gf)} ({pct([hit_flow(r) for r in gf]):.0f}%, p={binom_p(kf, len(gf)):.2f}) · "
              f"hidden {ka}/{len(ga)} ({pct([hit_abs(r) for r in ga]):.0f}%, p={binom_p(ka, len(ga)):.2f})")
        continue
    if not g:
        print(f"{name}: none"); continue
    kf, ka = sum(map(hit_flow, g)), sum(map(hit_abs, g))
    print(f"{name} (n={len(g)}): flow hit {kf}/{len(g)} = {pct([hit_flow(r) for r in g]):.0f}% (p={binom_p(kf, len(g)):.2f}) · "
          f"hidden player {ka}/{len(g)} = {pct([hit_abs(r) for r in g]):.0f}% (p={binom_p(ka, len(g)):.2f})")
cf = pct([hit_flow(r) for r in controls]); ca = pct([hit_abs(r) for r in controls])
print(f"Random moments (n={len(controls)}): flow {cf:.0f}% · hidden player {ca:.0f}%  ← this is the bar")
# ---------- reverse check ----------
print(f"\n=== Reverse check: if flow is unusually strong, is it worth following? ===")
print(f"Every 15 min the flow over the last {a.pre} min is computed. Signal: |σ| ≥ 2 (at most once per {a.horizon} min).")
print(f"Entry immediately, exit after {a.horizon} min, 0.11% fee deducted.\n")
base_big = sum(abs(r["move"]) >= a.move for r in controls) / max(1, len(controls)) * 100
for name, g in (("All strong flows (|σ| ≥ 2)", scan),
                ("  — very strong (|σ| ≥ 3)", [r for r in scan if abs(r["zf"]) >= 3]),
                ("  — strong flow with a QUIET price (|price σ| < 1)", [r for r in scan if abs(r["zc"]) < 1])):
    if not g:
        print(f"{name}: none"); continue
    net = [r["ret"] - 0.11 for r in g]
    win = sum(x > 0 for x in net)
    big = sum(r["big"] for r in g) / len(g) * 100
    print(f"{name}: signals {len(g)} · positive {win}/{len(g)} = {win / len(g) * 100:.0f}% (p={binom_p(win, len(g)):.2f}) · "
          f"mean {statistics.mean(net):+.2f}% · sharp move after: {big:.0f}% (normally {base_big:.1f}%)")
print("If the mean after fees > 0 and \"positive\" is clearly above 50%, it is a working signal.")
print("If strong flow almost never leads to a sharp move, it is useless as a warning,")
print("even if it does occur before sharp moves.")

print("\nHow to read: p is the probability of getting such a result by chance. p < 0.05 and a share clearly above")
print("random moments means the feature really says something about the coming move.")
print("\"Quiet before the move\" is the key row: if flow guesses there, someone was building")
print("a position in advance while the price stood still. If it guesses only in a noisy window, it is just")
print("the continuation of a move already under way, not knowledge of the future.")
print("A share clearly BELOW 50% with a small p is information too: the feature works the other way.")
print("The smart money hypothesis is supported if UNscheduled moves are guessed better")
print("than scheduled news (which nobody knows in advance).")
