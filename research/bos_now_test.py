"""
Тест 4: вход сразу на пробое BOS — проверка на монетах, которых не было в бэктестах.

ЗАЧЕМ: на BTC/ETH/SOL «вход сразу на пробое BOS» дважды дал около +0.07R. Но оба раза на тех же
данных, на которых мы перебирали варианты, — это может быть везением. Честная проверка — на
BNB, XRP, DOGE: на них ничего не подбиралось.

ПРАВИЛА — те же, ничего не меняем: часовой график, пробой по закрытию часа, вход по цене закрытия
этого часа, стоп за откатом перед пробоем, цель 2R, безубыток на 1R, выход через 48 ч, комиссия 0.11%.

УСПЕХ (записан в журнал до запуска): в среднем > 0R, в плюсе в R в обеих половинах года
и лучше случайных входов с такими же стопами.

    python research/bos_now_test.py                                   # BNB, XRP, DOGE за год
"""
import sys

if not any(x.startswith("--symbols") for x in sys.argv[1:]):
    sys.argv += ["--symbols", "BNBUSDT,XRPUSDT,DOGEUSDT"]

import statistics

import smc_backtest as sb

a = sb.a


def main():
    bos, choch, ctrl = [], [], []
    for sym in [s.strip().upper() for s in a.symbols.split(",") if s.strip()]:
        print(f"{sym}: загружаю {len(sb.days)} дней…")
        bars = sb.hourly(sym)
        if len(bars) < 500:
            print("  мало данных, пропускаю"); continue
        sb.SETUPS.clear()
        sb.backtest(sym, bars)
        g = [dict(x, sym=sym) for x in sb.SETUPS if "now_r" in x]
        b = [x for x in g if x["kind"] == "BOS"]
        bos += b
        choch += [x for x in g if x["kind"] == "CHoCH"]
        if b:
            ctrl += sb.control(sym, bars, [x["now_risk"] for x in b], len(b) * 20)
        print(f"  часов: {len(bars)}, пробоев BOS: {len(b)}")
    if not bos:
        raise SystemExit("Пробоев нет.")

    rows = lambda g: [{"pct": x["now_pct"], "r": x["now_r"], "t": x["t"], "sym": x["sym"]} for x in g]
    B = sorted(rows(bos), key=lambda x: x["t"])
    mid = B[len(B) // 2]["t"]
    print(f"\n=== Тест 4: вход сразу на пробое BOS · {a.symbols} · {a.days} дней ===\n")
    print(sb.summarize("BOS, вход сразу", B))
    h1 = [x for x in B if x["t"] < mid]
    h2 = [x for x in B if x["t"] >= mid]
    print(sb.summarize("  первая половина периода", h1))
    print(sb.summarize("  вторая половина периода", h2))
    for s in sorted({x["sym"] for x in B}):
        print(sb.summarize(f"  {s}", [x for x in B if x["sym"] == s]))
    print(sb.summarize("\nКонтроль: случайные входы с такими же стопами", ctrl))
    print(sb.summarize("Для справки — CHoCH, вход сразу", rows(choch)))

    m = statistics.mean(x["r"] for x in B)
    m1 = statistics.mean(x["r"] for x in h1)
    m2 = statistics.mean(x["r"] for x in h2)
    mc = statistics.mean(x["r"] for x in ctrl)
    print(f"\nВ R: всего {m:+.2f}R · половины {m1:+.2f}R / {m2:+.2f}R · контроль {mc:+.2f}R · "
          f"лучше контроля на {m - mc:+.2f}R")
    if m > 0 and m1 > 0 and m2 > 0 and m > mc:
        print("✅ Критерий из журнала выполнен: находка подтвердилась на новых монетах.")
        print("   Это ещё не доказательство прибыли (погрешность смотри выше), но уже повод")
        print("   запустить второй бумажный счёт с входом сразу на пробое BOS.")
    else:
        print("❌ Критерий не выполнен: +0.07R на BTC/ETH/SOL не повторился — скорее всего, это было везение.")
    print("\n⚠️ Пробои перекрываются по времени, реальная погрешность больше показанной ±.")


if __name__ == "__main__":
    main()
