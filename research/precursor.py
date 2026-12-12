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
ap.add_argument("--end", default="", help="последний день UTC, ГГГГ-ММ-ДД (по умолчанию — позавчера)")
ap.add_argument("--move", type=float, default=2.5, help="резкое движение = столько %% за --horizon мин")
ap.add_argument("--horizon", type=int, default=60)
ap.add_argument("--pre", type=int, default=120, help="окно до движения, мин")
ap.add_argument("--gap", type=int, default=15, help="зазор между окном и началом движения, мин")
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
    print(f"{sym}: загружаю {len(days)} дней минутных свечей…")
    bars = []
    for d in days:
        bars += fetch(sym, d)
    bars.sort()
    if len(bars) < 10000:
        print(f"  мало данных ({len(bars)} мин), пропускаю"); continue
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
    print(f"  резких движений ≥{a.move}% за {a.horizon} мин: {len(cand)}")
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
    raise SystemExit("Резких движений не найдено — уменьши --move или увеличь --days.")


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


print(f"\n=== Резкие движения (≥{a.move}% за {a.horizon} мин), окно до них: {a.pre} мин с зазором {a.gap} мин ===")
print("Поток σ  — покупки минус продажи по рынку, в сигмах от обычного (+ покупали, − продавали)")
print("Скрытый σ — поток минус сдвиг цены (+ скрытый продавец, − скрытый покупатель)\n")
print(f"{'время (Сеул)':<14}{'монета':<9}{'ход':>8}{'новость?':>10}{'поток σ':>9}{'угадал':>8}{'скрытый σ':>11}{'угадал':>8}")
for r in sorted(results, key=lambda r: r["t"]):
    print(f"{datetime.fromtimestamp(r['t'], KST).strftime('%d.%m %H:%M'):<14}{r['sym']:<9}{r['move']:>+7.2f}%"
          f"{'плановая' if r['sched'] else '':>10}{r['zf']:>+9.1f}{'✅' if hit_flow(r) else '❌':>7}"
          f"{r['abs']:>+11.1f}{'✅' if hit_abs(r) else '❌':>7}")

print("\n=== Итог: угадывают ли признаки направление? (монетка = 50%) ===")
groups = [("Все резкие движения", results),
          ("  — во время плановых новостей", [r for r in results if r["sched"]]),
          ("  — все остальные", [r for r in results if not r["sched"]]),
          ("  — только с сильным признаком (|σ| ≥ 2)", None)]
# the same event on BTC and ETH is one case, not two
uniq, seen = [], []
for r in sorted(results, key=lambda r: (r["t"], r["sym"] != "BTCUSDT")):
    if not any(abs(r["t"] - t) <= 1800 for t in seen):
        uniq.append(r); seen.append(r["t"])
# "quiet before the move": price barely moved in the window, so it is not the continuation of an ongoing crash
calm = [r for r in uniq if not r["sched"] and abs(r["zc"]) < 1]
groups += [("Уникальные события (BTC+ETH в одну минуту = 1)", uniq),
           ("  — неплановые, и до движения было ТИХО (цена < 1σ)", calm)]
for name, g in groups:
    if g is None:
        gf = [r for r in results if abs(r["zf"]) >= 2]
        ga = [r for r in results if abs(r["abs"]) >= 2]
        kf, ka = sum(map(hit_flow, gf)), sum(map(hit_abs, ga))
        print(f"{name}: поток {kf}/{len(gf)} ({pct([hit_flow(r) for r in gf]):.0f}%, p={binom_p(kf, len(gf)):.2f}) · "
              f"скрытый {ka}/{len(ga)} ({pct([hit_abs(r) for r in ga]):.0f}%, p={binom_p(ka, len(ga)):.2f})")
        continue
    if not g:
        print(f"{name}: нет"); continue
    kf, ka = sum(map(hit_flow, g)), sum(map(hit_abs, g))
    print(f"{name} (n={len(g)}): поток угадал {kf}/{len(g)} = {pct([hit_flow(r) for r in g]):.0f}% (p={binom_p(kf, len(g)):.2f}) · "
          f"скрытый игрок {ka}/{len(g)} = {pct([hit_abs(r) for r in g]):.0f}% (p={binom_p(ka, len(g)):.2f})")
cf = pct([hit_flow(r) for r in controls]); ca = pct([hit_abs(r) for r in controls])
print(f"Случайные моменты (n={len(controls)}): поток {cf:.0f}% · скрытый игрок {ca:.0f}%  ← это планка")
# ---------- reverse check ----------
print(f"\n=== Обратная проверка: если поток необычно сильный — стоит ли идти за ним? ===")
print(f"Каждые 15 мин считаем поток за последние {a.pre} мин. Сигнал: |σ| ≥ 2 (не чаще раза в {a.horizon} мин).")
print(f"Вход сразу, выход через {a.horizon} мин, комиссия 0.11% вычтена.\n")
base_big = sum(abs(r["move"]) >= a.move for r in controls) / max(1, len(controls)) * 100
for name, g in (("Все сильные потоки (|σ| ≥ 2)", scan),
                ("  — очень сильные (|σ| ≥ 3)", [r for r in scan if abs(r["zf"]) >= 3]),
                ("  — сильный поток при ТИХОЙ цене (|σ цены| < 1)", [r for r in scan if abs(r["zc"]) < 1])):
    if not g:
        print(f"{name}: нет"); continue
    net = [r["ret"] - 0.11 for r in g]
    win = sum(x > 0 for x in net)
    big = sum(r["big"] for r in g) / len(g) * 100
    print(f"{name}: сигналов {len(g)} · в плюсе {win}/{len(g)} = {win / len(g) * 100:.0f}% (p={binom_p(win, len(g)):.2f}) · "
          f"в среднем {statistics.mean(net):+.2f}% · резкое движение после: {big:.0f}% (обычно {base_big:.1f}%)")
print("Если «в среднем» после комиссии > 0, а «в плюсе» заметно больше 50% — это рабочий сигнал.")
print("Если сильный поток почти никогда не ведёт к резкому движению — он бесполезен как предупреждение,")
print("даже если перед резкими движениями он бывает.")

print("\nКак читать: p — вероятность получить такой результат случайно. p < 0.05 и процент заметно выше")
print("случайных моментов — признак действительно что-то говорит о будущем движении.")
print("«Тихо до движения» — главная строка: если поток угадывает там, значит кто-то набирал")
print("позицию заранее, пока цена стояла. Если угадывает только при шумном окне — это просто")
print("продолжение уже начавшегося движения, а не знание будущего.")
print("Процент заметно НИЖЕ 50% при малом p — тоже информация: признак работает наоборот.")
print("Гипотеза «умных денег» подтверждается, если у НЕплановых движений угадывание выше,")
print("чем у плановых новостей (их заранее не знает никто).")
