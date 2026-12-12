"""
Тест 2: «охота за стопами».

ВОПРОС: стопы SMC-сделок стоят в очевидных местах (за откатом перед пробоем).
Если их выбивают прицельно, то после выбитого стопа цена должна чаще, чем обычно,
разворачиваться и всё-таки доходить до цели сделки.

КАК ПРОВЕРЯЕМ (правила записаны в журнал до запуска):
  • Берём сделки стратегии (те же, что в smc_backtest.py), закрытые по исходному стопу.
  • Смотрим следующие 48 часов после стопа (со следующего часа — честно, без знания,
    что было внутри часа): дошла ли цена до цели сделки (2R) и вернулась ли к цене входа.
  • Контроль: случайные входы со стопами такого же размера, тоже выбитые по стопу,
    с тем же замером. У случайного стопа нет «очевидного уровня», поэтому охотиться за ним некому.
  • Успех теста — после выбитого стопа SMC цена доходит до цели заметно чаще, чем у контроля
    (разница больше погрешности).

    python research/stop_hunt.py                       # BTC, ETH, SOL за год (данные из того же кеша)
    python research/stop_hunt.py --symbols BTCUSDT --days 180
"""
import math
import random
import statistics

import smc_backtest as sb

a = sb.a
AFTER = 48          # сколько часов смотрим после стопа


def after_stop(bars, j, d, entry, stop):
    """Что было после стопа в баре j: (дошла до цели, вернулась ко входу, «спаслась бы» стопом на 0.25R дальше)."""
    risk = abs(entry - stop)
    target = entry + d * a.target * risk
    end = min(len(bars), j + 1 + AFTER)
    hit_target = back_to_entry = False
    worst = abs(bars[j][3] - stop) if d > 0 else abs(bars[j][2] - stop)   # насколько ушли за стоп в баре стопа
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
        if x["why"] != "стоп":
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
        if why == "стоп":
            out.append(after_stop(bars, j, d, entry, stop))
    return out


def share(rows, k):
    n = len(rows)
    p = sum(r[k] for r in rows) / n if n else 0
    return p, n


def line(name, rows):
    if not rows:
        return f"{name}: нет"
    pt, n = share(rows, 0)
    pe, _ = share(rows, 1)
    ps, _ = share(rows, 2)
    return (f"{name}: {n} выбитых стопов · дошла до цели {pt * 100:.0f}% · "
            f"вернулась ко входу {pe * 100:.0f}% · «спас бы» стоп на 0.25R дальше {ps * 100:.0f}%")


def diff_ci(p1, n1, p2, n2):
    se = math.sqrt(p1 * (1 - p1) / n1 + p2 * (1 - p2) / n2) if n1 and n2 else float("inf")
    return p1 - p2, 1.96 * se


def main():
    smc, ctrl = [], []
    for sym in [s.strip().upper() for s in a.symbols.split(",") if s.strip()]:
        print(f"{sym}: загружаю {len(sb.days)} дней…")
        bars = sb.hourly(sym)
        if len(bars) < 500:
            print("  мало данных, пропускаю"); continue
        trades = sb.backtest(sym, bars)
        risks = [x["risk_pct"] for x in trades] or [1.0]
        s = smc_stopped(bars, trades)
        c = control_stopped(bars, risks, len(s) * 20)
        print(f"  сделок: {len(trades)}, из них выбито по стопу: {len(s)}; контроль: {len(c)}")
        smc += s
        ctrl += c
    if not smc:
        raise SystemExit("Выбитых стопов нет.")

    print(f"\n=== Тест 2: охота за стопами · что было за {AFTER} ч после выбитого стопа ===\n")
    print(line("SMC, все", smc))
    print(line("  BOS", [r for r in smc if r[3] == "BOS"]))
    print(line("  CHoCH", [r for r in smc if r[3] == "CHoCH"]))
    smc_sorted = sorted(smc, key=lambda r: r[4])
    mid = smc_sorted[len(smc_sorted) // 2][4]
    print(line("  первая половина периода", [r for r in smc if r[4] < mid]))
    print(line("  вторая половина периода", [r for r in smc if r[4] >= mid]))
    print(line("\nКонтроль: случайные входы, тоже выбитые", ctrl))

    p1, n1 = share(smc, 0)
    p2, n2 = share(ctrl, 0)
    dlt, m = diff_ci(p1, n1, p2, n2)
    print(f"\nГлавная цифра: после стопа SMC цена доходит до цели на {dlt * 100:+.1f} п.п. "
          f"{'чаще' if dlt >= 0 else 'реже'}, чем у случайных (погрешность ±{m * 100:.1f} п.п.)")
    if dlt - m > 0:
        verdict = "✅ Разница больше погрешности: похоже на прицельное выбивание стопов"
    elif dlt + m < 0:
        verdict = "❌ Наоборот: после стопа SMC цена доходит до цели РЕЖЕ случайного — стоп выбивает настоящий разворот"
    else:
        verdict = "≈ Разницы нет: стопы SMC выбивает обычный шум, а не охота"
    print(verdict)
    print("\nКак читать:")
    print("  • «дошла до цели» — главный критерий из журнала.")
    print("  • «вернулась ко входу» и «спас бы стоп на 0.25R дальше» — только для понимания, не для решения;")
    print("    вторая цифра грубая: не знает порядка цен внутри часа.")
    print("  • Сделки и стопы перекрываются по времени, реальная погрешность больше показанной.")


if __name__ == "__main__":
    main()
