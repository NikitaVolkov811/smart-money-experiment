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
ap.add_argument("--end", default="", help="последний день UTC, ГГГГ-ММ-ДД (по умолчанию — позавчера)")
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
            exit_p, why = sl, ("безубыток" if sl == entry else "стоп")
        elif tp_hit:
            exit_p, why = target, "цель"
        else:
            if (hi >= be_trigger if direction > 0 else lo <= be_trigger) and not first:
                sl = entry
            continue
        pct = (exit_p - entry) / entry * 100 * direction - fee
        return pct, pct / (risk / entry * 100), j, why
    j = min(len(bars) - 1, i0 + a.maxhold)
    exit_p = bars[j][4]
    pct = (exit_p - entry) / entry * 100 * direction - fee
    return pct, pct / (risk / entry * 100), j, "время"      # R is after fees (since 08.12)


# ---------- signal search ----------
SETUPS = []      # all breaks, including those without a retest


def new_setup(sym, bars, i, d, level, stop, kind):
    """Break found at the close of hour i. Also computes what would happen with an entry RIGHT on the break."""
    c = bars[i][4]
    j24 = min(len(bars) - 1, i + 24)
    st = {"sym": sym, "t": bars[i][0], "kind": kind, "dir": d, "status": "ждёт",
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
                pending["setup"]["status"] = "без ретеста" if i - pending["i"] > a.retest else "сломан до ретеста"
                pending = None                      # no retest in time, or the setup broke
            elif (lo <= lvl * (1 - 0.0005)) if d > 0 else (hi >= lvl * (1 + 0.0005)):
                if i > busy_until:
                    pct, r, j, why = simulate(bars, i, d, lvl, pending["stop"])
                    trades.append({"mfe": pending["mfe"], "feat": pending["feat"], "sym": sym, "t": t, "kind": pending["kind"], "dir": d, "entry": lvl,
                                   "stop": pending["stop"], "risk_pct": abs(lvl - pending["stop"]) / lvl * 100,
                                   "pct": pct, "r": r, "why": why, "hold": j - i})
                    busy_until = j
                    pending["setup"]["status"] = "ретест"
                else:
                    pending["setup"]["status"] = "ретест (пропущен: уже в сделке)"
                pending = None
            else:
                track_mfe(pending, hi, lo)
                if cancel_r is not None and pending["mfe"] >= cancel_r:
                    pending["setup"]["status"] = "устарел"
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
                    pending["setup"]["status"] = "заменён новым пробоем"
                pending = {"i": i, "dir": 1, "level": last_high[1], "stop": stop, "kind": kind,
                           "setup": new_setup(sym, bars, i, 1, last_high[1], stop, kind),
                           "feat": features(bars, i, 1, last_high[0], lows_hist)}
                track_mfe(pending, hi, lo)
                if cancel_r is not None and pending["mfe"] >= cancel_r:
                    pending["setup"]["status"] = "устарел"; pending = None
        elif last_low and not low_broken and c < last_low[1]:
            low_broken = True
            kind = "BOS" if trend <= 0 else "CHoCH"
            trend = -1
            stop = max(b[2] for b in bars[last_low[0]:i + 1])
            risk = (stop - last_low[1]) / last_low[1] * 100
            if 0.2 <= risk <= 5 and (htf is None or htf(t + 3600) == -1):
                if pending:
                    pending["setup"]["status"] = "заменён новым пробоем"
                pending = {"i": i, "dir": -1, "level": last_low[1], "stop": stop, "kind": kind,
                           "setup": new_setup(sym, bars, i, -1, last_low[1], stop, kind),
                           "feat": features(bars, i, -1, last_low[0], highs_hist)}
                track_mfe(pending, hi, lo)
                if cancel_r is not None and pending["mfe"] >= cancel_r:
                    pending["setup"]["status"] = "устарел"; pending = None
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
        return f"{name}: нет сделок"
    p = [x["pct"] for x in g]
    n, m = len(p), statistics.mean(p)
    marg = 1.96 * statistics.stdev(p) / math.sqrt(n) if n > 1 else float("inf")
    win = sum(x > 0 for x in p) / n * 100
    cum, peak, dd = 0, 0, 0
    for x in p:
        cum += x; peak = max(peak, cum); dd = min(dd, cum - peak)
    rtxt = f" · {statistics.mean(x['r'] for x in g):+.2f}R" if all("r" in x for x in g) else ""
    verdict = "✅ плюс сверх погрешности" if m - marg > 0 else ("❌ минус сверх погрешности" if m + marg < 0 else "≈ не отличить от нуля")
    return (f"{name}: {n} сделок · в плюсе {win:.0f}% · в среднем {m:+.3f}% (±{marg:.3f})"
            f"{rtxt} · сумма {sum(p):+.1f}% · худшая просадка {dd:.1f}% · {verdict}")


def main():
    all_trades, all_ctrl = [], []
    f_trades, f_ctrl = [], []
    for sym in [s.strip().upper() for s in a.symbols.split(",") if s.strip()]:
        print(f"{sym}: загружаю {len(days)} дней…")
        bars = hourly(sym)
        if len(bars) < 500:
            print("  мало данных, пропускаю"); continue
        tr = backtest(sym, bars)
        print(f"  часов: {len(bars)}, сделок: {len(tr)}")
        all_trades += tr
        if tr:
            all_ctrl += control(sym, bars, [x["risk_pct"] for x in tr], len(tr) * 20)
        saved = list(SETUPS)
        htf = htf_trend_series(bars, 4)
        ftr = backtest(sym, bars, htf)
        SETUPS[:] = saved                      # the "retest vs immediate" breakdown uses the unfiltered version
        print(f"  с фильтром тренда 4 ч: сделок {len(ftr)}")
        f_trades += ftr
        if ftr:
            f_ctrl += control(sym, bars, [x["risk_pct"] for x in ftr], len(ftr) * 20, htf)

    if not all_trades:
        raise SystemExit("Сделок нет.")
    all_trades.sort(key=lambda x: x["t"])
    mid = all_trades[len(all_trades) // 2]["t"]

    print(f"\n=== BOS / CHoCH, вход на ретесте, 1 час · цель {a.target:g}R, безубыток на 1R, выход через {a.maxhold} ч, комиссия {a.fee}% ===\n")
    rows = [
        ("Все сделки", all_trades),
        ("  BOS (по тренду)", [x for x in all_trades if x["kind"] == "BOS"]),
        ("  CHoCH (разворот)", [x for x in all_trades if x["kind"] == "CHoCH"]),
        ("  лонги", [x for x in all_trades if x["dir"] > 0]),
        ("  шорты", [x for x in all_trades if x["dir"] < 0]),
        ("  первая половина периода", [x for x in all_trades if x["t"] < mid]),
        ("  вторая половина периода", [x for x in all_trades if x["t"] >= mid]),
    ]
    for s in sorted({x["sym"] for x in all_trades}):
        rows.append((f"  {s}", [x for x in all_trades if x["sym"] == s]))
    for name, g in rows:
        print(summarize(name, g))
    print(summarize("\nСлучайные входы с такими же стопами (контроль)", all_ctrl))
    diff = statistics.mean(x["pct"] for x in all_trades) - statistics.mean(x["pct"] for x in all_ctrl)
    print(f"Стратегия лучше случайных входов на {diff:+.3f}% за сделку "
          f"(контроль тоже в минусе: комиссия + осторожное правило «сначала стоп»)")

    # ---------- higher-timeframe filter ----------
    print("\n=== С фильтром тренда 4 ч: лонги только при восходящей структуре 4 ч, шорты — при нисходящей ===\n")
    if f_trades:
        f_trades.sort(key=lambda x: x["t"])
        fmid = f_trades[len(f_trades) // 2]["t"]
        for name, g in (("Все сделки с фильтром", f_trades),
                        ("  BOS", [x for x in f_trades if x["kind"] == "BOS"]),
                        ("  CHoCH", [x for x in f_trades if x["kind"] == "CHoCH"]),
                        ("  первая половина периода", [x for x in f_trades if x["t"] < fmid]),
                        ("  вторая половина периода", [x for x in f_trades if x["t"] >= fmid])):
            print(summarize(name, g))
        print(summarize("Контроль: случайные входы ПО тренду 4 ч", f_ctrl))
        print(summarize("Для сравнения — без фильтра (как выше)", all_trades))
        d1 = statistics.mean(x["r"] for x in f_trades) - statistics.mean(x["r"] for x in all_trades)
        d2 = statistics.mean(x["r"] for x in f_trades) - statistics.mean(x["r"] for x in f_ctrl)
        print(f"\nФильтр изменил результат стратегии на {d1:+.2f}R за сделку.")
        print(f"Стратегия с фильтром лучше случайных входов по тренду 4 ч на {d2:+.2f}R.")
        print("Как читать: если фильтр помог, но случайные входы по тренду 4 ч дают то же самое —")
        print("работает тренд 4 ч, а не паттерн BOS/CHoCH. Паттерн полезен, только если он лучше этого контроля.")
    else:
        print("Сделок с фильтром нет.")

    # ---------- breakdown: is the retest entry to blame ----------
    print("\n=== Вход на ретесте или сразу на пробое? ===")
    print("Обе версии считаются честно (без знания будущего): та же логика стопа, цели и безубытка.\n")
    for kind in ("BOS", "CHoCH"):
        g = [x for x in SETUPS if x["kind"] == kind and x["status"] != "ждёт"]
        if not g:
            continue
        filled = sum(x["status"].startswith("ретест") for x in g)
        print(f"{kind}: пробоев {len(g)}, ретест случился в {filled / len(g) * 100:.0f}% случаев")
        print("   " + summarize("Вход сразу на пробое", [{"pct": x["now_pct"], "r": x["now_r"]} for x in g if "now_pct" in x]))
        print("   " + summarize("Вход на ретесте     ", [x for x in all_trades if x["kind"] == kind]))
        print()
    print("Как читать: если «вход сразу» заметно лучше ретеста — ретест отбирает худшие случаи")
    print("(настоящий пробой убегает без возврата, ложный — возвращается и исполняет лимитку).")
    print("Если обе версии около контроля — сам пробой структуры ничего не предсказывает.")
    print("Сравнивай в R (в единицах риска): у входа сразу стоп дальше, поэтому в % его плюсы и минусы крупнее.")
    print("⚠️ Сделки перекрываются по времени и зависят от одного и того же пути цены, поэтому реальная")
    print("  погрешность больше показанной ±. Решают только большие и устойчивые различия.")

    why = {}
    for x in all_trades:
        why[x["why"]] = why.get(x["why"], 0) + 1
    print("\nКак закрывались сделки: " + ", ".join(f"{k} {v}" for k, v in sorted(why.items(), key=lambda kv: -kv[1])))
    print(f"Средний риск (расстояние до стопа): {statistics.mean(x['risk_pct'] for x in all_trades):.2f}%")

    with open("smc_trades.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["время (Сеул)", "монета", "сигнал", "сторона", "вход", "стоп", "риск %", "результат %", "результат R", "выход", "часов"])
        for x in all_trades:
            w.writerow([datetime.fromtimestamp(x["t"], KST).strftime("%Y-%m-%d %H:%M"), x["sym"], x["kind"],
                        "лонг" if x["dir"] > 0 else "шорт", x["entry"], round(x["stop"], 6), round(x["risk_pct"], 3),
                        round(x["pct"], 3), round(x["r"], 2), x["why"], x["hold"]])
    print("\nВсе сделки: smc_trades.csv")
    print("\nКак читать: стратегия работает, если «в среднем» > 0 сверх погрешности (✅), в ОБЕИХ половинах")
    print("периода, и заметно лучше случайных входов. Плюс только в одной половине — подгонка под прошлое.")


if __name__ == "__main__":
    main()
