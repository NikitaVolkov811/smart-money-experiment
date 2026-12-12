"""
Retro check of the "smart wallet" hypothesis on Bybit trade history.

HYPOTHESIS: before a big drop someone quietly sells (iceberg) at a local top.
Footprint: at the top, market buyers bought A LOT, yet the price never went higher,
and then the drop came. For a rise it is the mirror image: a lot sold at the bottom, price did not go lower.

    python research/absorb.py                                   # BTC, Friday 4.12 – Saturday 5.12 (Seoul)
    python research/absorb.py --source binance          # same on Binance futures (where most volume is)
    python research/absorb.py --symbol ETHUSDT
    python research/absorb.py --start "2026-12-04 00:00" --end "2026-12-05 12:00" --band 0.1

Times in arguments and in the report are Seoul time. Data: public.bybit.com or data.binance.vision
(downloaded once into history/). Output: console + absorb_<source>_<coin>.html.
"""
import argparse
import csv
import gzip
import io
import json
import os
import statistics
import urllib.request
import zipfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
ap = argparse.ArgumentParser()
ap.add_argument("--symbol", default="BTCUSDT")
ap.add_argument("--start", default="2026-12-04 00:00", help="Сеул")
ap.add_argument("--end", default="2026-12-05 12:00", help="Сеул")
ap.add_argument("--band", type=float, default=0.1, help="зона у вершины/дна, %% от цены")
ap.add_argument("--before", type=int, default=60, help="сколько минут до экстремума считать объём")
ap.add_argument("--swing", type=int, default=90, help="экстремум = не обновлялся ± столько минут")
ap.add_argument("--cache", default="history")
ap.add_argument("--source", default="bybit", choices=["bybit", "binance", "binance-spot"],
                help="bybit — перпетуал Bybit; binance — фьючерсы Binance USDT-M; binance-spot — спот Binance")
a = ap.parse_args()

t_start = datetime.strptime(a.start, "%Y-%m-%d %H:%M").replace(tzinfo=KST)
t_end = datetime.strptime(a.end, "%Y-%m-%d %H:%M").replace(tzinfo=KST)
# take an extra 12 h after the end to see what happened next
t_load_end = t_end + timedelta(hours=12)


def kst(ts):
    return datetime.fromtimestamp(ts, KST).strftime("%d.%m %H:%M")


# ---------- loading ----------
SOURCES = {
    "bybit": ("https://public.bybit.com/trading/{s}/{s}{d}.csv.gz", "{s}{d}.csv.gz"),
    "binance": ("https://data.binance.vision/data/futures/um/daily/aggTrades/{s}/{s}-aggTrades-{d}.zip",
                "binance_um_{s}-aggTrades-{d}.zip"),
    "binance-spot": ("https://data.binance.vision/data/spot/daily/aggTrades/{s}/{s}-aggTrades-{d}.zip",
                     "binance_spot_{s}-aggTrades-{d}.zip"),
}


def download(url, path):
    print(f"  качаю {url}")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=600) as r, open(path + ".part", "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        os.replace(path + ".part", path)
        return True
    except Exception as e:
        print(f"  ! не скачалось ({e}) — возможно, файл за этот день ещё не выложен")
        return False


def to_sec(t):
    t = float(t)
    return t / 1e6 if t > 1e14 else t / 1e3 if t > 1e11 else t   # µs / ms / s


def load_day(day):
    os.makedirs(a.cache, exist_ok=True)
    url_t, name_t = SOURCES[a.source]
    path = os.path.join(a.cache, name_t.format(s=a.symbol, d=day))
    if not os.path.exists(path) and not download(url_t.format(s=a.symbol, d=day), path):
        return
    if a.source == "bybit":
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                yield float(row["timestamp"]), row["side"], float(row["price"]), float(row["size"])
        return
    # Binance aggTrades: agg_id, price, qty, first_id, last_id, time, is_buyer_maker[, best_match]
    with zipfile.ZipFile(path) as z, z.open(z.namelist()[0]) as raw:
        for row in csv.reader(io.TextIOWrapper(raw, encoding="utf-8")):
            if not row or not row[0][:1].isdigit():      # header row
                continue
            maker_is_buyer = row[6].strip().lower() == "true"
            yield to_sec(row[5]), ("Sell" if maker_is_buyer else "Buy"), float(row[1]), float(row[2])


days = sorted({(t_start - timedelta(hours=2) + timedelta(days=i)).astimezone(timezone.utc).strftime("%Y-%m-%d")
               for i in range((t_load_end - t_start).days + 2)})
print(f"{a.symbol} [{a.source}]: {a.start} — {a.end} (Сеул), дни UTC: {', '.join(days)}")

# 1-minute bars + volume by price level within the minute
bars = {}                                  # minute_ts -> [o,h,l,c,buy_usd,sell_usd]
levels = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))   # minute -> bucket -> [buy, sell]
lo_ts, hi_ts = (t_start - timedelta(minutes=a.before + a.swing)).timestamp(), t_load_end.timestamp()
bucket_w = None
n = 0
for day in days:
    for ts, side, p, q in load_day(day):
        if not lo_ts <= ts <= hi_ts:
            continue
        if bucket_w is None:
            bucket_w = p * 0.0002          # ~0.02% of the price: for BTC ≈ $10
        m = int(ts // 60 * 60)
        usd = p * q
        b = bars.get(m)
        if b is None:
            bars[m] = [p, p, p, p, 0.0, 0.0]
            b = bars[m]
        b[1] = max(b[1], p); b[2] = min(b[2], p); b[3] = p
        k = 4 if side == "Buy" else 5
        b[k] += usd
        levels[m][int(p // bucket_w)][k - 4] += usd
        n += 1
if not bars:
    raise SystemExit("Нет данных за этот период.")
print(f"  сделок: {n:,}, минут: {len(bars):,}")

mins = sorted(bars)
idx = {m: i for i, m in enumerate(mins)}
H = [bars[m][1] for m in mins]
L = [bars[m][2] for m in mins]
C = [bars[m][3] for m in mins]


def price_at(m):
    i = idx.get(m)
    if i is None:
        later = [x for x in mins if x >= m]
        return C[idx[later[0]]] if later else C[-1]
    return C[i]


# ---------- extremes ----------
def swings():
    out, w = [], a.swing
    for i, m in enumerate(mins):
        if not t_start.timestamp() <= m <= t_end.timestamp():
            continue
        lo, hi = max(0, i - w), min(len(mins), i + w + 1)
        if H[i] == max(H[lo:hi]):
            out.append(("high", m, H[i]))
        if L[i] == min(L[lo:hi]):
            out.append(("low", m, L[i]))
    # drop consecutive duplicates (plateaus)
    res = []
    for s in out:
        if res and res[-1][0] == s[0] and s[1] - res[-1][1] < a.swing * 60:
            continue
        res.append(s)
    return res


def absorbed(kind, m, price):
    """How much opposing market volume traded in the zone near the extreme over `before` min before it and 10 min after."""
    band = price * a.band / 100
    b_lo, b_hi = int((price - band) // bucket_w), int((price + band) // bucket_w)
    vol = 0.0
    for mm in range(m - a.before * 60, m + 10 * 60 + 1, 60):
        for bk, (buy, sell) in levels.get(mm, {}).items():
            if b_lo <= bk <= b_hi:
                vol += buy if kind == "high" else sell
    return vol


rows = []
for kind, m, price in swings():
    vol = absorbed(kind, m, price)
    after = {}
    for hrs in (1, 4, 12):
        p2 = price_at(m + hrs * 3600)
        after[hrs] = (p2 - price) / price * 100
    # "in the hypothesis direction": down after a top, up after a bottom
    sign = -1 if kind == "high" else 1
    rows.append({"kind": kind, "t": m, "price": price, "vol": vol,
                 **{f"move_{h}h": after[h] for h in after},
                 **{f"ok_{h}h": after[h] * sign for h in after}})

if not rows:
    raise SystemExit("Экстремумов не найдено — увеличь период или уменьши --swing.")
med = statistics.median(r["vol"] for r in rows) or 1
for r in rows:
    r["x"] = r["vol"] / med

# ---------- largest drop and rise ----------
def biggest_move(direction):
    best = (0, None, None)
    span = 12 * 60
    sel = [i for i, m in enumerate(mins) if t_start.timestamp() <= m <= t_end.timestamp()]
    for i in sel:
        j = min(len(mins) - 1, i + span)
        seg = C[i:j + 1]
        if direction == "down":
            k = min(range(len(seg)), key=seg.__getitem__)
        else:
            k = max(range(len(seg)), key=seg.__getitem__)
        mv = (seg[k] - C[i]) / C[i] * 100
        if (direction == "down" and mv < best[0]) or (direction == "up" and mv > best[0]):
            best = (mv, mins[i], mins[i + k])
    return best


dn, up = biggest_move("down"), biggest_move("up")

# ---------- report ----------
L_ = []
L_.append(f"\n=== {a.symbol}: экстремумы и поглощённый объём ===")
L_.append(f"Объём = встречные рыночные сделки в зоне ±{a.band}% у экстремума за {a.before} мин до него.")
L_.append(f"Для вершины — покупки (кто-то в них продавал), для дна — продажи (кто-то в них покупал).")
L_.append(f"Обычный экстремум: ${med/1e6:.1f} млн. «×» — во сколько раз больше обычного.\n")
L_.append(f"{'время (Сеул)':<13}{'тип':<8}{'цена':>11}{'объём':>12}{'×':>6}{'через 1ч':>10}{'4ч':>8}{'12ч':>8}")
for r in sorted(rows, key=lambda r: r["t"]):
    L_.append(f"{kst(r['t']):<13}{'вершина' if r['kind'] == 'high' else 'дно':<8}{r['price']:>11,.1f}"
              f"{'$' + format(r['vol']/1e6, '.1f') + 'M':>12}{r['x']:>6.1f}"
              f"{r['move_1h']:>+9.2f}%{r['move_4h']:>+7.2f}%{r['move_12h']:>+7.2f}%")

if dn[1]:
    L_.append(f"\n📉 Крупнейшее падение: {dn[0]:+.2f}% с {kst(dn[1])} ({price_at(dn[1]):,.0f}) до {kst(dn[2])} ({price_at(dn[2]):,.0f})")
    pre = [r for r in rows if r["kind"] == "high" and dn[1] - 6 * 3600 <= r["t"] <= dn[1] + 15 * 60]
    if pre:
        top = max(pre, key=lambda r: r["vol"])
        L_.append(f"   Вершина перед ним с наибольшим поглощением: {kst(top['t'])}, {top['price']:,.1f}, "
                  f"${top['vol']/1e6:.1f}M — в {top['x']:.1f} раз больше обычного")
    else:
        L_.append("   Отдельной вершины за 6 ч до падения не найдено.")
if up[1]:
    L_.append(f"📈 Крупнейший рост: {up[0]:+.2f}% с {kst(up[1])} ({price_at(up[1]):,.0f}) до {kst(up[2])} ({price_at(up[2]):,.0f})")

# test of the hypothesis itself: extremes with large absorption vs ordinary ones
big = [r for r in rows if r["x"] >= 2]
normal = [r for r in rows if r["x"] < 2]
L_.append("\n=== Проверка гипотезы ===")
L_.append("Если «умный кошелёк» есть, после экстремумов с БОЛЬШИМ поглощением цена чаще и сильнее")
L_.append("уходит в обратную сторону (с вершины вниз, со дна вверх), чем после обычных.\n")
for name, grp in (("Большое поглощение (×2 и больше)", big), ("Обычные экстремумы", normal)):
    if not grp:
        L_.append(f"{name}: нет"); continue
    parts = []
    for h in (1, 4, 12):
        v = [r[f"ok_{h}h"] for r in grp]
        parts.append(f"{h}ч: {statistics.mean(v):+.2f}% (угадал {sum(x > 0 for x in v)}/{len(v)})")
    L_.append(f"{name}, n={len(grp)}:\n   " + " · ".join(parts))
L_.append("\n⚠️ Экстремумов за полтора дня немного — это иллюстрация на одном эпизоде, а не статистика.")
L_.append("   Вершина по определению — место разворота, поэтому «угадал» у всех вершин будет высоким;")
L_.append("   смотреть нужно на РАЗНИЦУ между большим поглощением и обычными экстремумами.")
text = "\n".join(L_)
print(text)

# ---------- chart ----------
iso = lambda ts: datetime.fromtimestamp(ts, KST).strftime("%Y-%m-%dT%H:%M:%S")
vis = [m for m in mins if t_start.timestamp() - 3600 <= m <= t_load_end.timestamp()]
traces = [{"x": [iso(m) for m in vis], "y": [bars[m][3] for m in vis], "name": "цена", "line": {"width": 1, "color": "#888"}}]
for kind, color, name in (("high", "red", "вершина: скрытый продавец?"), ("low", "green", "дно: скрытый покупатель?")):
    g = [r for r in rows if r["kind"] == kind]
    traces.append({"x": [iso(r["t"]) for r in g], "y": [r["price"] for r in g], "mode": "markers", "name": name,
                   "marker": {"color": color, "size": [min(45, 6 + r["x"] * 5) for r in g], "opacity": 0.6},
                   "text": [f"${r['vol']/1e6:.1f}M · ×{r['x']:.1f}" for r in g], "hoverinfo": "text+y"})
flow_buy = [bars[m][4] / 1e6 for m in vis]
flow_sell = [-bars[m][5] / 1e6 for m in vis]
traces.append({"x": [iso(m) for m in vis], "y": flow_buy, "type": "bar", "name": "покупки по рынку $M", "yaxis": "y2", "marker": {"color": "green"}})
traces.append({"x": [iso(m) for m in vis], "y": flow_sell, "type": "bar", "name": "продажи по рынку $M", "yaxis": "y2", "marker": {"color": "red"}})
layout = {"title": f"{a.symbol} [{a.source}]: где прятался крупный игрок? (размер кружка = поглощённый объём)",
          "height": 750, "hovermode": "closest", "barmode": "relative", "legend": {"orientation": "h"},
          "yaxis": {"domain": [0.35, 1]}, "yaxis2": {"domain": [0, 0.28], "title": "$M/мин"},
          "shapes": [{"type": "rect", "xref": "x", "yref": "paper", "x0": iso(t_end.timestamp()), "x1": iso(t_load_end.timestamp()),
                      "y0": 0, "y1": 1, "fillcolor": "#eee", "opacity": 0.4, "line": {"width": 0}}]}
html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{a.symbol} поглощение</title>
<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script></head><body style="font-family:sans-serif;margin:20px">
<div id="c"></div><pre style="background:#f5f5f5;padding:12px;white-space:pre-wrap">{text}</pre>
<script>Plotly.newPlot('c',{json.dumps(traces)},{json.dumps(layout)},{{responsive:true}});</script></body></html>"""
out = f"absorb_{a.source}_{a.symbol}.html"
open(out, "w", encoding="utf-8").write(html)
print(f"\nГрафик: {out} (серая зона — 12 ч после конца периода, только чтобы видеть, что было дальше)")
