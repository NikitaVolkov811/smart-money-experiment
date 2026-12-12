"""
Journal exploration: where does the result differ from a coin flip at all?

    python research/explore.py              # the whole journal data/signals.csv
    python research/explore.py --from 2026-12-05 --to 2026-12-06

IMPORTANT: this is a SEARCH for ideas, not proof. Out of dozens of slices a couple
will be "positive" by chance. A found idea is tested only on NEW days
that did not take part here.
"""
import argparse
import csv
import math
import os
import statistics
from collections import defaultdict
from datetime import datetime

ap = argparse.ArgumentParser()
ap.add_argument("--file", default=os.path.join("data", "signals.csv"))
ap.add_argument("--fee", type=float, default=0.11)
ap.add_argument("--min", type=int, default=30, help="минимум сигналов в срезе")
ap.add_argument("--from", dest="d_from", default="")
ap.add_argument("--to", dest="d_to", default="")
a = ap.parse_args()

rows = list(csv.DictReader(open(a.file, encoding="utf-8")))
if a.d_from:
    rows = [r for r in rows if r["opened"][:10] >= a.d_from]
if a.d_to:
    rows = [r for r in rows if r["opened"][:10] <= a.d_to]
H = sorted(int(k[4:-1]) for k in rows[0] if k.startswith("ret_")) if rows else []
print(f"Сигналов: {len(rows)} · период {rows[0]['opened'][:16]} — {rows[-1]['opened'][:16]}" if rows else "Журнал пуст")
if not rows:
    raise SystemExit


def f(x, d=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def bucket(v, edges, labels):
    for e, lab in zip(edges, labels):
        if v < e:
            return lab
    return labels[-1]


def hour_block(r):
    h = int(r["opened"][11:13])
    return f"{h // 4 * 4:02d}–{h // 4 * 4 + 4:02d} ч (Сеул)"


SLICES = {
    "Тип и сторона": lambda r: f"{'сделка' if r['type'] == 'trade' else 'заявка'} · {'покупатель' if r['direction'] == 'buy' else 'продавец'}",
    "Монета": lambda r: r["symbol"],
    "Объём": lambda r: bucket(f(r["usd"]), [1e6, 5e6, 2e7], ["< $1M", "$1–5M", "$5–20M", "> $20M"]),
    "Ордеров в серии": lambda r: "—" if r["type"] != "trade" else bucket(f(r.get("orders"), 1), [2, 4, 10], ["1", "2–3", "4–9", "10+"]),
    "Расстояние стены": lambda r: "—" if r["type"] != "wall" else bucket(abs(f(r["dist_pct"])), [0.3, 0.6, 1.0], ["0.1–0.3%", "0.3–0.6%", "0.6–1.0%", "> 1%"]),
    "Стена × медиана": lambda r: "—" if r["type"] != "wall" else bucket(f(r["x_median"]), [20, 50, 200], ["10–20×", "20–50×", "50–200×", "> 200×"]),
    "Судьба стены": lambda r: r["fate"] if r["type"] == "wall" else "—",
    "Сколько жила стена": lambda r: "—" if r["type"] != "wall" or not r.get("fate_after_s") else bucket(f(r["fate_after_s"]), [30, 120, 600], ["< 30 с", "30 с–2 мин", "2–10 мин", "> 10 мин"]),
    "Время суток": hour_block,
}


def stats(rets):
    n = len(rets)
    mean = statistics.mean(rets)
    sd = statistics.stdev(rets) if n > 1 else 0
    return n, mean, 1.96 * sd / math.sqrt(n) if n > 1 else float("inf")


flags = []
for name, key in SLICES.items():
    groups = defaultdict(list)
    for r in rows:
        k = key(r)
        if k != "—":
            groups[k].append(r)
    if len(groups) < 2:
        continue
    print(f"\n=== {name} ===")
    print(f"{'срез':<26}{'n':>5} " + " ".join(f"{'за ' + str(h) + 'м':>9}" for h in H) + f"  {'против ' + str(H[1] if len(H) > 1 else H[0]) + 'м':>11}")
    for k in sorted(groups):
        g = groups[k]
        cells, n = [], len(g)
        for h in H:
            _, mean, _ = stats([f(r[f"ret_{h}m"]) - a.fee for r in g])
            cells.append(f"{mean:+9.2f}")
        mh = H[1] if len(H) > 1 else H[0]
        n, m_against, marg = stats([-f(r[f"ret_{mh}m"]) - a.fee for r in g])
        _, m_for, _ = stats([f(r[f"ret_{mh}m"]) - a.fee for r in g])
        mark = ""
        if n >= a.min:
            if m_for - marg > 0:
                mark = "  ← ЗА: плюс сверх погрешности"; flags.append((name, k, "за", m_for, n))
            elif m_against - marg > 0:
                mark = "  ← ПРОТИВ: плюс сверх погрешности"; flags.append((name, k, "против", m_against, n))
        else:
            mark = "  (мало данных)"
        print(f"{k:<26}{n:>5} " + " ".join(cells) + f"  {m_against:+11.2f}{mark}")

print("\n" + "=" * 60)
print("Числа — средний результат на сделку в %, комиссия вычтена.")
print("«за» — идти в сторону крупного игрока, «против» — в обратную.")
if flags:
    print(f"\nКандидаты в идеи ({len(flags)}):")
    for name, k, side, m, n in flags:
        print(f"  • {name}: {k} — идти {side.upper()}, {m:+.2f}% (n={n})")
    n_tests = sum(1 for _ in SLICES) * 4
    print(f"\n⚠️ Проверено около {n_tests} срезов. Даже без всякой закономерности 1–2 из них")
    print("  оказались бы «в плюсе» случайно. Кандидат становится находкой, только если")
    print("  у него есть объяснение И он повторится на новых днях.")
else:
    print("\nНи один срез не выходит в плюс сверх погрешности — ни «за», ни «против».")
