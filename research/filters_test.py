"""
Тест 6: фильтры SMC — по одному против контроля.

Стратегия та же, что в боте: BOS/CHoCH, 1 ч, вход на ретесте, цель 2R, безубыток на 1R, 48 ч.
Фильтр не меняет правила входа — он только оставляет часть сделок. Поэтому честный вопрос:
сделки С признаком лучше, чем сделки БЕЗ него?

ФИЛЬТРЫ (определения записаны в журнал до запуска, менять нельзя):
  sweep    — снятие ликвидности: откат перед пробоем зашёл за предыдущую впадину/вершину.
  strength — сильный пробой: свеча пробоя по размаху ≥ 1.5 медианы 24 предыдущих часов,
             тело ≥ 60% размаха и в сторону пробоя.
  fvg      — имбаланс: у свечи пробоя (или предыдущей) есть разрыв со свечой за две до неё.

ВАЖНО: признаки связаны с размером стопа (у «снятия ликвидности» откат глубже → стоп дальше).
А от размера стопа результат зависит и сам по себе: комиссия в R меньше, правило «сначала стоп»
реже срабатывает. На случайном рынке это даёт ложный «плюс» фильтру. Поэтому каждую группу
сравниваем со СВОИМ контролем — случайными входами с такими же стопами, — и смотрим на
«преимущество» = результат группы − результат её контроля.

УСПЕХ (один и тот же для всех трёх):
  преимущество сделок с признаком больше, чем у сделок без него, в обеих половинах года,
  и разница больше погрешности с поправкой на три попытки (интервал 98.3% вместо 95%).
  Тогда — проверка на чистых данных (BNB/XRP/DOGE и прошлый год), только после этого — в бота.

R и % — после комиссии.

    python research/filters_test.py --filter sweep
    python research/filters_test.py --filter strength
    python research/filters_test.py --filter fvg
    python research/filters_test.py --filter sweep --symbols BNBUSDT,XRPUSDT,DOGEUSDT      # проверка на чистых данных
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
Z = 2.39          # 98.3% — поправка на три фильтра (Бонферрони: 5% / 3)
NAMES = {"sweep": "снятие ликвидности", "strength": "сильный пробой", "fvg": "имбаланс (FVG)"}


def stats(g):
    xs = [x["r"] for x in g]
    if len(xs) < 2:
        return (xs[0] if xs else 0.0), float("inf"), len(xs)
    return statistics.mean(xs), statistics.stdev(xs), len(xs)


def r_line(name, g):
    if not g:
        return f"{name}: нет сделок"
    m, sd, n = stats(g)
    pm = statistics.mean(x["pct"] for x in g)
    win = sum(x["pct"] > 0 for x in g) / n * 100
    return f"{name}: {n} сделок · в плюсе {win:.0f}% · {m:+.2f}R (±{Z * sd / math.sqrt(n):.2f}) · {pm:+.3f}% на сделку"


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
        print(f"{sym}: загружаю {len(sb.days)} дней…")
        bars = sb.hourly(sym)
        if len(bars) < 500:
            print("  мало данных, пропускаю"); continue
        t = sb.backtest(sym, bars)
        for grp in (True, False):
            g = [x for x in t if x["feat"][key] == grp]
            if g:
                c = sb.control(sym, bars, [x["risk_pct"] for x in g], len(g) * 20)
                (ctrl_yes if grp else ctrl_no).extend(c)
                for x in g:                       # контроль той же монеты и тех же стопов
                    x["ctrl"] = statistics.mean(y["r"] for y in c)
        trades += t
        print(f"  сделок: {len(t)}, с признаком «{NAMES[key]}»: {sum(x['feat'][key] for x in t)}")
    if not trades:
        raise SystemExit("Сделок нет.")
    trades.sort(key=lambda x: x["t"])
    mid = trades[len(trades) // 2]["t"]

    yes = [x for x in trades if x["feat"][key]]
    no = [x for x in trades if not x["feat"][key]]
    print(f"\n=== Тест 6: фильтр «{NAMES[key]}» · {a.symbols} · {a.days} дней · R и % после комиссии ===\n")
    print(r_line("Все сделки (как сейчас в боте)", trades))
    print(r_line("  С признаком", yes))
    print(r_line("  Без признака", no))
    for kind in ("BOS", "CHoCH"):
        print(r_line(f"  {kind} с признаком", [x for x in yes if x["kind"] == kind]))

    print(r_line("\nКонтроль для сделок с признаком (случайные, те же стопы)", ctrl_yes))
    print(r_line("Контроль для сделок без признака", ctrl_no))

    edge = lambda g: [{"r": x["r"] - x["ctrl"]} for x in g]     # результат минус свой контроль
    ey, en = edge(yes), edge(no)
    print(f"\nПреимущество над своим контролем: с признаком {stats(ey)[0]:+.2f}R, без признака {stats(en)[0]:+.2f}R")
    d, m = diff(ey, en)
    print(f"С признаком лучше, чем без, на {d:+.2f}R (погрешность ±{m:.2f}R, интервал 98.3%)")
    ok_halves = True
    for name, f in (("первая половина", lambda x: x["t"] < mid), ("вторая половина", lambda x: x["t"] >= mid)):
        y = edge([x for x in yes if f(x)])
        n = edge([x for x in no if f(x)])
        dh = (stats(y)[0] - stats(n)[0]) if y and n else 0
        ok_halves &= dh > 0
        print(f"  {name}: с признаком {stats(y)[0]:+.2f}R ({len(y)}), без {stats(n)[0]:+.2f}R ({len(n)}) → {dh:+.2f}R")

    if d - m > 0 and ok_halves:
        print("\n✅ Критерий выполнен. Следующий шаг — проверка на чистых данных:")
        print(f"   python research/filters_test.py --filter {key} --symbols BNBUSDT,XRPUSDT,DOGEUSDT")
        print(f"   python research/filters_test.py --filter {key} --symbols BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,XRPUSDT,DOGEUSDT --end 2025-12-06")
    elif d > 0 and ok_halves:
        print("\n≈ С признаком лучше в обеих половинах, но разница в пределах погрешности — не доказано.")
    else:
        print("\n❌ Критерий не выполнен: признак не отделяет хорошие сделки от плохих.")
    print("\n⚠️ Сделки перекрываются по времени, реальная погрешность больше показанной ±.")


if __name__ == "__main__":
    main()
