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
        return f"{name}: нет сделок"
    m, ci = mean_ci([x["r"] for x in g])
    win = sum(x["r"] > 0 for x in g) / len(g) * 100
    v = "✅ плюс" if m - ci > 0 else ("❌ минус" if m + ci < 0 else "≈ ноль")
    return f"{name}: {len(g)} сделок · в плюсе {win:.0f}% · в среднем {m:+.2f}R (±{ci:.2f}) · {v}"


def main():
    base, ruled = [], {x: [] for x in VARIANTS}
    for sym in [s.strip().upper() for s in a.symbols.split(",") if s.strip()]:
        print(f"{sym}: загружаю {len(sb.days)} дней…")
        bars = sb.hourly(sym)
        if len(bars) < 500:
            print("  мало данных, пропускаю"); continue
        b = sb.backtest(sym, bars)
        base += b
        msg = [f"без правила {len(b)}"]
        for x in VARIANTS:
            t = sb.backtest(sym, bars, cancel_r=x)
            ruled[x] += t
            msg.append(f"с отменой на {x:g}R {len(t)}")
        print("  сделок: " + ", ".join(msg))
    if not base:
        raise SystemExit("Сделок нет.")

    base.sort(key=lambda x: x["t"])
    mid = base[len(base) // 2]["t"]
    halves = (("первая половина", lambda x: x["t"] < mid), ("вторая половина", lambda x: x["t"] >= mid))

    print(f"\n=== Тест 3: отмена устаревшего сетапа · цель {a.target:g}R, выход через {a.maxhold} ч ===\n")
    print(r_line("Без правила (как сейчас)", base))
    for n, f in halves:
        print(r_line(f"  {n}", [x for x in base if f(x)]))
    late = [x["mfe"] for x in base]
    print(f"\nКак далеко цена уходила до ретеста: медиана {statistics.median(late):.2f}R, "
          f"≥1R — {sum(v >= 1 for v in late) / len(late) * 100:.0f}% сделок, "
          f"≥2R — {sum(v >= 2 for v in late) / len(late) * 100:.0f}%")

    for x in VARIANTS:
        tag = "основной" if x == VARIANTS[0] else "запасной"
        print(f"\n--- Отмена, если до ретеста ушла на {x:g}R ({tag} вариант) ---")
        gone = [t for t in base if t["mfe"] >= x]
        kept = [t for t in base if t["mfe"] < x]
        print(r_line("Сделки, которые правило отменило бы", gone))
        print(r_line("Остальные сделки", kept))
        new = sorted(ruled[x], key=lambda t: t["t"])
        print(r_line("Стратегия с правилом (пересчитана целиком)", new))
        ok_halves = True
        for n, f in halves:
            nb = [t for t in base if f(t)]
            nn = [t for t in new if f(t)]
            d = (statistics.mean(t["r"] for t in nn) if nn else 0) - (statistics.mean(t["r"] for t in nb) if nb else 0)
            ok_halves &= d > 0
            print(f"  {n}: {statistics.mean(t['r'] for t in nn) if nn else 0:+.2f}R против {statistics.mean(t['r'] for t in nb):+.2f}R без правила ({d:+.2f}R)")
        mg, cg = mean_ci([t["r"] for t in gone]) if gone else (0.0, float("inf"))
        worse = bool(gone) and mg + cg < 0
        if worse and ok_halves:
            v = "✅ Успех по критерию: отменённые сетапы в минусе сверх погрешности, и с правилом лучше в обеих половинах"
        elif ok_halves:
            v = "≈ С правилом чуть лучше в обеих половинах, но отменённые сделки не хуже сверх погрешности — эффект не доказан"
        else:
            v = "❌ Критерий не выполнен: правило не улучшает результат стабильно"
        print(v)

    print("\nКак читать:")
    print("  • Решение принимаем по основному варианту (1R). Два варианта = две попытки, поэтому успех")
    print("    только запасного (2R) — повод проверить его на BNB/XRP/DOGE, а не сразу внедрять.")
    print("  • «Пересчитана целиком» честнее, чем просто выкинуть сделки: пока бот не в сделке,")
    print("    он может взять следующий сетап.")
    print("  • Сделки перекрываются по времени, реальная погрешность больше показанной.")


if __name__ == "__main__":
    main()
