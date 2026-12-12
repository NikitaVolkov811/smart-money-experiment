"""
Whale Bot v3 — experiment "Can smart money be tracked through large volume?"

HYPOTHESIS
  When large volume appears in the market, the price moves its way more often
  than after a random entry, and enough to cover fees.

TWO SIGNAL TYPES
  🧱 Order  — a large limit order in the book (an INTENTION, may be a fake).
  💥 Trade  — a large market buy/sell (REAL money has already gone in).

HOW IT IS TESTED (no money)
  Each signal opens a virtual position in the large player's direction:
    large buyer → virtual buy, large seller → virtual sell.
  The result is measured after 5, 15 and 60 minutes.
  For comparison, a "coin flip": random entries at random moments.

VERDICT (per signal type, after 100+ signals)
  ✅ smart money is visible — mean result after fees > 0 with a margin (95%)
  🔄 works the other way    — better to go AGAINST large volume
  ❌ no different from a coin flip
  ⏳ not enough data

Journal: data/signals.csv, data/baseline.csv.
"""

import asyncio
import csv
import json
import logging
import math
import os
import random
import re
import statistics
import time
from datetime import datetime, timedelta, timezone

import aiohttp

import smc_live


# ================= settings =================
def load_dotenv(path=".env"):
    if not os.path.exists(path):
        return False
    vals = {}
    for line in open(path, encoding="utf-8-sig"):
        line = line.split("#", 1)[0].strip()   # strip comments
        if "=" in line:
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip().strip('"').strip("'")   # if a key repeats, the last one wins
    for k, v in vals.items():
        os.environ[k] = v   # .env overrides terminal variables (VS Code may inject stale ones)
    return True

ENV_FOUND = load_dotenv()
E = os.getenv

TG_TOKEN = E("TG_TOKEN", "")
TG_CHAT_ID = E("TG_CHAT_ID", "")
CATEGORY = E("CATEGORY", "linear")
DEPTH = int(E("DEPTH", "200"))
SYMBOLS_RAW = E("SYMBOLS", "BTCUSDT:3000000:500000,ETHUSDT:1500000:300000,NVDAUSDT:500000:100000")
WALL_MULT = float(E("WALL_MULT", "10"))
WALL_ZONE_PCT = float(E("WALL_ZONE_PCT", "1.5"))
WALL_MIN_DIST_PCT = float(E("WALL_MIN_DIST_PCT", "0.1"))   # closer to the price it is not a wall, just an ordinary buy/sell
TOUCH_PCT = float(E("TOUCH_PCT", "0.05"))
GONE_SHARE = float(E("GONE_SHARE", "0.3"))
WALL_COOLDOWN = float(E("WALL_COOLDOWN_MIN", "30")) * 60
TRADE_COOLDOWN = float(E("TRADE_COOLDOWN_SEC", "60"))         # orders with a shorter gap than this = one series
WALL_MIN_LIFE = float(E("WALL_MIN_LIFE_SEC", "45"))           # an order counts as a wall only after standing this long
ALERT_SERIES = E("ALERT_SERIES", "0") == "1"                   # report every order inside a series
HORIZONS = [int(x) for x in E("HORIZONS_MIN", "5,15,60").split(",")]
MAIN_H = int(E("MAIN_HORIZON_MIN", "15"))
FEE_PCT = float(E("FEE_PCT", "0.11"))
BASELINE_EVERY = float(E("BASELINE_EVERY_MIN", "15")) * 60
MIN_SIGNALS = int(E("MIN_SIGNALS", "100"))
STOCKS = {x.strip().upper() for x in E("STOCK_SYMBOLS", "NVDAUSDT").split(",") if x.strip()}
ALERT_WALLS = E("ALERT_WALLS", "1") == "1"
ALERT_TRADES = E("ALERT_TRADES", "1") == "1"
ALERT_FATE = E("ALERT_FATE", "1") == "1"
ALERT_RESULTS = E("ALERT_RESULTS", "1") == "1"
SMART_ENABLED = E("SMART_MONEY_ENABLED", "1") == "1"   # 0 = the smart money experiment is switched off entirely
ALERT_INTERIM = E("ALERT_INTERIM", "0") == "1"   # send interim measurements (5, 15 min)
STALE_MIN = float(E("STALE_MIN", "10"))   # price unchanged for this many minutes = market is frozen, measurements paused
MAX_LATE_SEC = 120   # if the bot was off and missed a measurement by more than this, the position is discarded
SUMMARY_HOUR = int(E("SUMMARY_HOUR", "9"))
TZ = timezone(timedelta(hours=float(E("TZ_OFFSET", "9"))))
DATA_DIR = E("DATA_DIR", "data")
DRY_RUN = E("DRY_RUN", "0") == "1"

SYMBOLS = {}
for item in SYMBOLS_RAW.split(","):
    p = item.strip().split(":")
    if p[0]:
        SYMBOLS[p[0].upper()] = (float(p[1]) if len(p) > 1 else 1e6, float(p[2]) if len(p) > 2 else 3e5)

WS_URL = f"wss://stream.bybit.com/v5/public/{CATEGORY}"
TG_API = f"https://api.telegram.org/bot{TG_TOKEN}"
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("whale")

SIGNAL_FIELDS = ["opened", "symbol", "type", "direction", "usd", "orders", "max_order_usd", "price",
                 "x_median", "dist_pct", "entry", *[f"ret_{h}m" for h in HORIZONS],
                 "fate", "fate_after_s", "us_market_open"]
STATE_VERSION = 4
BASE_FIELDS = ["opened", "symbol", "entry", *[f"ret_{h}m" for h in HORIZONS], "us_market_open"]


# ================= utilities =================
def money(x):
    return f"${x/1e6:.2f} млн" if x >= 1e6 else f"${x/1e3:.0f} тыс" if x >= 1e3 else f"${x:.0f}"

def px(p):
    return f"{p:,.6f}".rstrip("0").rstrip(".") if p < 1 else f"{p:,.2f}"

def ago(sec):
    sec = int(sec)
    return f"{sec // 3600} ч {sec % 3600 // 60} мин" if sec >= 3600 else f"{sec // 60} мин {sec % 60} с"

def us_market_open(ts):
    """NYSE/Nasdaq regular session: Mon–Fri 14:30–21:00 UTC (holidays and daylight saving time ignored)."""
    d = datetime.fromtimestamp(ts, timezone.utc)
    m = d.hour * 60 + d.minute
    return int(d.weekday() < 5 and 14 * 60 + 30 <= m < 21 * 60)

def stamp(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d %H:%M:%S")

def append_csv(name, fields, row):
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, name)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            header = f.readline().strip().split(",")
        if header != fields:   # journal from an older version: set it aside and start a new one
            old = path.replace(".csv", f"_old_{datetime.now(TZ).strftime('%Y%m%d_%H%M%S')}.csv")
            os.rename(path, old)
            log.info("Старый журнал %s переименован в %s", name, os.path.basename(old))
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if new:
            w.writeheader()
        w.writerow(row)

def read_csv(name):
    path = os.path.join(DATA_DIR, name)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


# ================= order book =================
class OrderBook:
    def __init__(self):
        self.bids, self.asks = {}, {}

    def apply(self, typ, data):
        if typ == "snapshot":
            self.bids.clear(); self.asks.clear()
        for key, book in (("b", self.bids), ("a", self.asks)):
            for p, s in data.get(key, []):
                p, s = float(p), float(s)
                if s == 0:
                    book.pop(p, None)
                else:
                    book[p] = s

    def mid(self):
        if self.bids and self.asks:
            return (max(self.bids) + min(self.asks)) / 2

    def size_usd(self, side, price):
        return (self.bids if side == "buy" else self.asks).get(price, 0) * price

    def biggest(self, side):
        book, mid = (self.bids if side == "buy" else self.asks), self.mid()
        if not mid:
            return None
        levels = [(p * s, p, abs(p - mid) / mid * 100) for p, s in book.items()]
        levels = [lv for lv in levels if lv[2] <= WALL_ZONE_PCT]
        if len(levels) < 5:
            return None
        med = statistics.median(u for u, _, _ in levels)          # "typical order" across the whole zone
        far = [lv for lv in levels if lv[2] >= WALL_MIN_DIST_PCT]  # only a level away from the price can be a wall
        if not far:
            return None
        top_usd, top_p, _ = max(far)
        return top_p, top_usd, (top_usd / med if med else 0)


# ================= signal = virtual position =================
class Signal:
    def __init__(self, sym, typ, direction, usd_, price, entry, t, mult=0.0):
        self.sym, self.type, self.dir = sym, typ, direction        # type: wall/trade; dir: buy/sell
        self.usd, self.price, self.entry, self.t0, self.mult = usd_, price, entry, t, mult
        self.dist = (price - entry) / entry * 100
        self.rets, self.fate, self.fate_t, self.touched = {}, None, None, False
        self.orders, self.max_order, self.last_t = 1, usd_, t

    @property
    def sign(self):
        return 1 if self.dir == "buy" else -1

    @property
    def who(self):
        return "покупатель" if self.dir == "buy" else "продавец"

    def row(self):
        return {"opened": stamp(self.t0), "symbol": self.sym, "type": self.type, "direction": self.dir,
                "usd": round(self.usd), "orders": self.orders, "max_order_usd": round(self.max_order),
                "price": self.price, "x_median": round(self.mult, 1),
                "dist_pct": round(self.dist, 3), "entry": self.entry,
                **{f"ret_{h}m": round(self.rets[h], 4) for h in HORIZONS},
                "fate": self.fate or ("стояла" if self.type == "wall" else ""),
                "fate_after_s": round(self.fate_t - self.t0) if self.fate_t else "",
                "us_market_open": us_market_open(self.t0)}


    def to_dict(self):
        d = dict(self.__dict__); d["rets"] = {str(k): v for k, v in self.rets.items()}; return d

    @classmethod
    def from_dict(cls, d):
        s = cls.__new__(cls); s.__dict__.update(d); s.rets = {int(k): v for k, v in d["rets"].items()}; return s

    def line(self, mid=None):
        kind = "заявка" if self.type == "wall" else "сделка"
        done = " · ".join(f"{h} мин: {self.rets[h]:+.2f}%" for h in HORIZONS if h in self.rets)
        now = f"сейчас {(mid - self.entry) / self.entry * 100 * self.sign:+.2f}%" if mid else ""
        fate = f" · {self.fate}" if self.fate else ""
        ser = f" ×{self.orders}" if self.orders > 1 else ""
        return (f"{self.sym} {kind}{ser} {self.who} {money(self.usd)} ({stamp(self.t0)[11:16]}): "
                + " · ".join(x for x in (done, now) if x) + fate)


class Baseline:
    def __init__(self, sym, mid, t):
        self.sym, self.entry, self.t0, self.rets = sym, mid, t, {}

    def to_dict(self):
        return {"sym": self.sym, "entry": self.entry, "t0": self.t0, "rets": {str(k): v for k, v in self.rets.items()}}

    @classmethod
    def from_dict(cls, d):
        b = cls(d["sym"], d["entry"], d["t0"]); b.rets = {int(k): v for k, v in d["rets"].items()}; return b


OPEN_FILE = "open.json"


def load_open():
    path = os.path.join(DATA_DIR, OPEN_FILE)
    if not os.path.exists(path):
        return [], []
    try:
        d = json.load(open(path, encoding="utf-8"))
        if d.get("v") != STATE_VERSION:
            log.info("open.json от старой версии — открытые позиции не восстанавливаю")
            return [], []
        return ([Signal.from_dict(x) for x in d.get("signals", []) if x["sym"] in SYMBOLS],
                [Baseline.from_dict(x) for x in d.get("baseline", []) if x["sym"] in SYMBOLS])
    except Exception as e:
        log.warning("Не смог прочитать %s: %s", OPEN_FILE, e)
        return [], []


# ================= experiment results =================
GROUPS = [
    ("🪙 Крипта", lambda r: r["symbol"] not in STOCKS),
    ("📈 Акции — биржа США открыта", lambda r: r["symbol"] in STOCKS and r["us_market_open"] == "1"),
    ("🌙 Акции — биржа США закрыта", lambda r: r["symbol"] in STOCKS and r["us_market_open"] == "0"),
]


def verdict(rets, coin):
    net = [r - FEE_PCT for r in rets]
    n, mean = len(net), statistics.mean(net)
    win = sum(x > 0 for x in net) / n * 100
    L = [f"    Сигналов: {n} · в плюсе: {win:.0f}%"
         + (f" (монетка {coin:.0f}%)" if coin is not None else "")
         + f" · в среднем: {mean:+.2f}% на сделку"]
    if n < MIN_SIGNALS:
        L.append(f"    ⏳ мало данных ({n} из {MIN_SIGNALS})")
        return L
    margin = 1.96 * statistics.stdev(net) / math.sqrt(n)
    against = statistics.mean([-r - FEE_PCT for r in rets])
    if mean - margin > 0:
        L.append(f"    ✅ умные деньги видны — за ними выгодно идти (даже в худшем случае {mean - margin:+.2f}%)")
    elif against - margin > 0:
        L.append(f"    🔄 работает наоборот — выгоднее идти ПРОТИВ крупного объёма ({against:+.2f}%)")
    else:
        L.append(f"    ❌ преимущества нет — ни «за», ни «против» не заработать после комиссии (±{margin:.2f}%)")
    return L


def _norm(rows):
    """Old rows without the us_market_open column (from v2): derive it from the entry time."""
    out = []
    for r in rows:
        if r.get("us_market_open") not in ("0", "1"):
            try:
                t = datetime.strptime(r["opened"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ).timestamp()
                r["us_market_open"] = str(us_market_open(t))
            except (KeyError, ValueError):
                continue
        out.append(r)
    return out


def stats_text():
    sig, base = _norm(read_csv("signals.csv")), _norm(read_csv("baseline.csv"))
    col = f"ret_{MAIN_H}m"
    L = ["📊 <b>Эксперимент: видны ли умные деньги?</b>",
         f"Результат через {MAIN_H} мин после сигнала, комиссия {FEE_PCT}% учтена.",
         "«В плюсе» — доля сигналов, где идти за крупным игроком было бы выгодно.",
         "🎲 Монетка — случайный вход; это планка, которую надо побить.\n"]
    if not sig and not base:
        return "\n".join(L) + f"Пока пусто: первые итоги появятся через {HORIZONS[-1]} мин после первого сигнала."
    for gname, fits in GROUPS:
        g_sig = [r for r in sig if fits(r)]
        g_base = [r for r in base if fits(r)]
        if not g_sig and not g_base:
            continue
        L.append(f"<b>{gname}</b>")
        coin = None
        if g_base:
            r = [float(b[col]) for b in g_base]
            both = r + [-x for x in r]
            coin = sum(x - FEE_PCT > 0 for x in both) / len(both) * 100
            L.append(f"  🎲 Монетка: {len(r)} входов, в плюсе {coin:.0f}%")
        for typ, title in (("trade", "💥 Крупные сделки"), ("wall", "🧱 Крупные заявки")):
            rows = [x for x in g_sig if x["type"] == typ]
            L.append(f"  {title}")
            if not rows:
                L.append("    пока нет закрытых сигналов")
                continue
            L += verdict([float(x[col]) for x in rows], coin)
            by = {}
            for dname, dkey in (("за покупателями", "buy"), ("за продавцами", "sell")):
                part = [float(x[col]) - FEE_PCT for x in rows if x["direction"] == dkey]
                if part:
                    by[dkey] = statistics.mean(part)
                    win = sum(p > 0 for p in part) / len(part) * 100
                    L.append(f"    {dname}: {len(part)} сигн., в плюсе {win:.0f}%, в среднем {by[dkey]:+.2f}%")
            if len(by) == 2:
                neutral = (by["buy"] + by["sell"]) / 2
                L.append(f"    ⚖️ без учёта тренда: {neutral:+.2f}% (среднее покупок и продаж поровну)")
                if by["buy"] * by["sell"] < 0 and abs(by["buy"] - by["sell"]) > 0.3:
                    L.append("    ⚠️ одна сторона в плюсе, другая в минусе — это тренд рынка, а не умные деньги")
            if typ == "trade":   # hypothesis: the larger the series, the "smarter" the money
                for lo, hi, name in ((0, 1e6, "до $1 млн"), (1e6, 5e6, "$1–5 млн"), (5e6, float("inf"), "от $5 млн")):
                    part = [float(x[col]) - FEE_PCT for x in rows if lo <= float(x["usd"]) < hi]
                    if part:
                        win = sum(p > 0 for p in part) / len(part) * 100
                        L.append(f"    {name}: {len(part)} сигн., в плюсе {win:.0f}%, в среднем {statistics.mean(part):+.2f}%")
            if typ == "wall":
                for fate, txt in (("сняли", "👻 убрали до подхода цены"), ("съели", "🍽 съели"),
                                  ("удержала", "🛡 удержали цену"), ("стояла", "⏸ простояли без касания")):
                    part = [float(x[col]) - FEE_PCT for x in rows if x["fate"] == fate]
                    if part:
                        L.append(f"    {txt}: {len(part) / len(rows) * 100:.0f}%, результат {statistics.mean(part):+.2f}%")
        L.append("")
    L.append(f"Вердикт ставится после {MIN_SIGNALS}+ сигналов в группе.")
    return "\n".join(L)


# ================= bot =================
class WhaleBot:
    def __init__(self, session, clock=time.time):
        self.s, self.clock = session, clock
        self.books = {s: OrderBook() for s in SYMBOLS}
        self.open, self.bases = load_open()
        if self.open or self.bases:
            log.info("Восстановил с диска: %s открытых позиций, %s входов монетки", len(self.open), len(self.bases))
        self.last_save = 0
        self.candidates = {}            # (sym, dir, price) -> (first_seen, usd, mult)
        self.smc = smc_live.SMCEngine(self, SYMBOLS) if smc_live.ENABLED else None
        self.last_mid, self.mid_changed, self.stale = {}, {}, set()
        self.flickers = {}              # how many "flickering" orders were discarded
        self.cooldown = {}
        self.last_base = {s: 0 for s in SYMBOLS}
        self.started, self.ws_ok = clock(), False

    # ---------- Telegram / console ----------
    async def send(self, text):
        if DRY_RUN or not TG_TOKEN:
            print("\n" + re.sub(r"</?b>", "", text) + "\n"); return
        try:
            async with self.s.post(f"{TG_API}/sendMessage", timeout=aiohttp.ClientTimeout(total=10),
                                   json={"chat_id": TG_CHAT_ID, "text": text, "parse_mode": "HTML"}) as r:
                if r.status == 429:
                    await asyncio.sleep((await r.json()).get("parameters", {}).get("retry_after", 5))
                    await self.send(text)
                elif r.status != 200:
                    log.warning("Telegram %s: %s", r.status, await r.text())
        except Exception as e:
            log.warning("Telegram: %s", e)

    async def tg_commands(self):
        if DRY_RUN or not TG_TOKEN:
            return
        offset = 0
        while True:
            try:
                async with self.s.get(f"{TG_API}/getUpdates", params={"offset": offset, "timeout": 30},
                                      timeout=aiohttp.ClientTimeout(total=40)) as r:
                    for u in (await r.json()).get("result", []):
                        offset = u["update_id"] + 1
                        msg = u.get("message") or {}
                        if str(msg.get("chat", {}).get("id")) != str(TG_CHAT_ID):
                            continue
                        cmd = (msg.get("text") or "").split()[0].split("@")[0].lower() if msg.get("text") else ""
                        if cmd == "/stats":
                            await self.send(self.stats_text())
                        elif cmd == "/smc" and self.smc:
                            await self.send(self.smc.stats_text({s: b.mid() for s, b in self.books.items()}))
                        elif cmd == "/status":
                            await self.send(self.status_text())
                        elif cmd in ("/start", "/help"):
                            await self.send(HELP)
            except Exception as e:
                log.warning("getUpdates: %s", e)
                await asyncio.sleep(5)

    # ---------- Bybit stream ----------
    def handle(self, m):
        topic = m.get("topic", "")
        if topic.startswith("orderbook."):
            book = self.books[topic.split(".")[-1]]
            book.apply(m.get("type", "delta"), m["data"])
            book.updated = self.clock()
        elif topic.startswith("publicTrade."):
            return self.on_trades(m["data"])

    async def on_trades(self, trades):
        if not SMART_ENABLED:
            return
        groups = {}
        for t in trades:
            g = groups.setdefault((t["s"], t["S"], t["T"]), [0.0, 0.0, float("inf"), 0.0])
            p, v = float(t["p"]), float(t["v"])
            g[0] += v; g[1] += p * v; g[2] = min(g[2], p); g[3] = max(g[3], p)
        now = self.clock()
        for (sym, side, _), (qty, val, lo, hi) in groups.items():
            if val < SYMBOLS[sym][1]:
                continue
            d = "buy" if side == "Buy" else "sell"
            act = "КУПИЛ" if d == "buy" else "ПРОДАЛ"
            rng = px(lo) if lo == hi else f"{px(lo)}–{px(hi)}"
            # series: an order in the same direction soon after the previous one is added to the open signal
            series = next((x for x in self.open if x.type == "trade" and x.sym == sym and x.dir == d
                           and now - x.last_t < TRADE_COOLDOWN), None)
            if series:
                series.usd += val; series.orders += 1; series.last_t = now
                series.max_order = max(series.max_order, val)
                if ALERT_SERIES:
                    await self.send(f"↪️ {sym}: ещё {act} {money(val)} ({rng}) — "
                                    f"серия: {series.orders} ордеров, всего {money(series.usd)}")
                continue
            # entry no better than the trade price itself: we only see the trade after it has happened
            mid = self.books[sym].mid() or (lo + hi) / 2
            entry = max(mid, hi) if d == "buy" else min(mid, lo)
            self.open.append(Signal(sym, "trade", d, val, (lo + hi) / 2, entry, now))
            if ALERT_TRADES:
                await self.send(f"💥 <b>{sym}: крупный игрок {act} по рынку</b>\n"
                                f"Объём: <b>{money(val)}</b> одним ордером, цена {rng}\n"
                                f"📝 Проверка: виртуально {'покупаю' if d == 'buy' else 'продаю'} по {px(entry)}, "
                                f"смотрю результат через {', '.join(map(str, HORIZONS))} мин. "
                                f"Следующие ордера в ту же сторону в течение {TRADE_COOLDOWN:.0f} с войдут в эту же серию")

    async def ws_loop(self):
        topics = [f"orderbook.{DEPTH}.{s}" for s in SYMBOLS] + [f"publicTrade.{s}" for s in SYMBOLS]
        backoff = 1
        while True:
            try:
                async with self.s.ws_connect(WS_URL) as ws:
                    for i in range(0, len(topics), 10):
                        await ws.send_json({"op": "subscribe", "args": topics[i:i + 10]})
                    log.info("Подключён к Bybit: %s", ", ".join(SYMBOLS))
                    self.ws_ok, backoff = True, 1
                    pinger = asyncio.create_task(self._ping(ws))
                    try:
                        async for msg in ws:
                            if msg.type != aiohttp.WSMsgType.TEXT:
                                break
                            m = json.loads(msg.data)
                            if m.get("op") == "subscribe" and not m.get("success", True):
                                log.error("Bybit не принял тикер: %s — проверь название в SYMBOLS", m.get("ret_msg"))
                            r = self.handle(m)
                            if r:
                                await r
                    finally:
                        pinger.cancel()
            except Exception as e:
                log.warning("Связь с Bybit: %s", e)
            self.ws_ok = False
            log.info("Переподключение через %s с", backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)

    async def _ping(self, ws):
        while True:
            await asyncio.sleep(20)
            await ws.send_json({"op": "ping"})

    # ---------- analysis every 2 seconds ----------
    async def tick(self):
        t = self.clock()
        for sym, book in self.books.items():
            mid = book.mid()
            if not mid:
                continue
            if await self.is_stale(sym, book, mid, t):
                continue
            if self.smc:
                await self.smc.on_price(sym, mid, t)
            await self.detect_walls(sym, book, mid, t)
            await self.update_signals(sym, book, mid, t)
            self.update_baseline(sym, mid, t)
        if t - self.last_save >= 10:
            self.save_open(); self.last_save = t

    async def is_stale(self, sym, book, mid, t):
        """Market is frozen (exchange closed / stream stuck): price not changing or the book not updating."""
        if self.last_mid.get(sym) != mid:
            self.last_mid[sym], self.mid_changed[sym] = mid, t
        no_feed = t - getattr(book, "updated", t) > 60
        frozen = t - self.mid_changed.get(sym, t) > STALE_MIN * 60
        stale = no_feed or frozen
        if stale and sym not in self.stale:
            self.stale.add(sym)
            # positions caught by the freeze would be measured at a "dead" price, so they are discarded
            killed = [x for x in self.open if x.sym == sym]
            self.open = [x for x in self.open if x.sym != sym]
            self.bases = [x for x in self.bases if x.sym != sym]
            self.candidates = {k: v for k, v in self.candidates.items() if k[0] != sym}
            reason = "стакан не обновляется" if no_feed else f"цена не меняется {STALE_MIN:.0f} мин"
            log.info("%s: %s — пауза, выброшено позиций: %s", sym, reason, len(killed))
            if SMART_ENABLED:
                await self.send(f"⏸ <b>{sym}</b>: {reason} — похоже, рынок стоит. Замеры на паузе, "
                                f"{len(killed)} открытых позиций не идут в статистику (их цена была бы недостоверной).")
        elif not stale and sym in self.stale:
            self.stale.discard(sym)
            log.info("%s: цена снова двигается — продолжаю", sym)
            if SMART_ENABLED:
                await self.send(f"▶️ <b>{sym}</b>: цена снова двигается, продолжаю замеры.")
        return stale

    def save_open(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = os.path.join(DATA_DIR, OPEN_FILE + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"v": STATE_VERSION, "saved": self.clock(),
                       "mids": {s: b.mid() for s, b in self.books.items()},
                       "signals": [x.to_dict() for x in self.open],
                       "baseline": [x.to_dict() for x in self.bases]}, f, ensure_ascii=False)
        os.replace(tmp, os.path.join(DATA_DIR, OPEN_FILE))

    async def detect_walls(self, sym, book, mid, t):
        if not SMART_ENABLED:
            return
        # 1) new candidates: the largest level in the zone that passes the thresholds
        for d in ("buy", "sell"):
            b = book.biggest(d)
            if not b:
                continue
            price, val, mult = b
            key = (sym, d, price)
            if val < SYMBOLS[sym][0] or mult < WALL_MULT or key in self.candidates:
                continue
            if t - self.cooldown.get(("wall",) + key, 0) < WALL_COOLDOWN:
                continue
            if any(s.type == "wall" and s.sym == sym and s.dir == d and s.price == price for s in self.open):
                continue
            self.candidates[key] = (t, val, mult)
        # 2) candidates that stood for WALL_MIN_LIFE become walls; flickering ones are discarded
        for key in [k for k in self.candidates if k[0] == sym]:
            first, val0, mult = self.candidates[key]
            _, d, price = key
            cur = book.size_usd(d, price)
            if cur < val0 * 0.5:
                del self.candidates[key]
                self.flickers[sym] = self.flickers.get(sym, 0) + 1
                continue
            if t - first < WALL_MIN_LIFE:
                continue
            del self.candidates[key]
            self.cooldown[("wall",) + key] = t
            s = Signal(sym, "wall", d, cur, price, mid, t, mult)
            self.open.append(s)
            if ALERT_WALLS:
                where = "ниже" if price < mid else "выше"
                await self.send(
                    f"🧱 <b>{sym}: крупный {s.who} держит заявку</b>\n"
                    f"Хочет {'купить' if d == 'buy' else 'продать'} на <b>{money(cur)}</b> по {px(price)} "
                    f"({abs(s.dist):.2f}% {where} текущей цены {px(mid)})\n"
                    f"В {mult:.0f} раз больше обычной заявки рядом, стоит уже {t - first:.0f} с\n"
                    f"📝 Проверка: виртуально {'покупаю' if d == 'buy' else 'продаю'} по {px(mid)}, "
                    f"смотрю результат через {', '.join(map(str, HORIZONS))} мин")

    async def update_signals(self, sym, book, mid, t):
        if not SMART_ENABLED:
            self.open.clear()
            return
        done = []
        for s in (s for s in self.open if s.sym == sym):
            if s.type == "wall" and s.fate is None:
                await self.check_fate(s, book, mid, t)
            for h in HORIZONS:
                if h not in s.rets and t - s.t0 >= h * 60:
                    if t - s.t0 - h * 60 > MAX_LATE_SEC:   # the bot was off at measurement time, so the data is inaccurate
                        s.dead = True
                        break
                    s.rets[h] = (mid - s.entry) / s.entry * 100 * s.sign
                    if ALERT_INTERIM and h != HORIZONS[-1]:
                        net = s.rets[h] - FEE_PCT
                        await self.send(f"⏱ <b>{s.sym}: {h} мин</b> после {'заявки' if s.type == 'wall' else 'сделки'} "
                                        f"{money(s.usd)} ({s.who}): {s.rets[h]:+.2f}% "
                                        f"(после комиссии {net:+.2f}% {'✅' if net > 0 else '❌'})")
            if getattr(s, "dead", False):
                self.open.remove(s)
                log.info("Пропущен замер (бот был выключен) — позиция %s %s выброшена", s.sym, s.type)
                continue
            if len(s.rets) == len(HORIZONS):
                done.append(s)
        for s in done:
            append_csv("signals.csv", SIGNAL_FIELDS, s.row())
            self.open.remove(s)
            if ALERT_RESULTS:
                await self.send(self.result_text(s))

    async def check_fate(self, s, book, mid, t):
        if (s.dir == "buy" and mid <= s.price * (1 + TOUCH_PCT / 100)) or \
           (s.dir == "sell" and mid >= s.price * (1 - TOUCH_PCT / 100)):
            s.touched = True
        if book.size_usd(s.dir, s.price) < s.usd * GONE_SHARE:
            s.fate = "съели" if s.touched else "сняли"
        elif s.touched and abs(mid - s.price) / s.price * 100 > TOUCH_PCT * 6:
            s.fate = "удержала"
        if not s.fate:
            return
        s.fate_t = t
        if ALERT_FATE:
            what = f"заявку {'на покупку' if s.dir == 'buy' else 'на продажу'} {money(s.usd)} по {px(s.price)}"
            text = {
                "сняли": f"👻 <b>{s.sym}: {what} убрали</b> через {ago(t - s.t0)}\n"
                         f"Цена до неё даже не дошла → похоже на обманку (спуфинг)",
                "съели": f"🍽 <b>{s.sym}: {what} исполнили</b> через {ago(t - s.t0)}\n"
                         f"Цена дошла, и встречные {'продавцы' if s.dir == 'buy' else 'покупатели'} её съели → заявка не удержала",
                "удержала": f"🛡 <b>{s.sym}: {what} удержала цену</b>\n"
                            f"Цена дошла до неё и развернулась → крупный игрок защитил уровень",
            }[s.fate]
            await self.send(text)

    def result_text(self, s):
        main = s.rets[MAIN_H] if MAIN_H in s.rets else s.rets[HORIZONS[-1]]
        ok = main - FEE_PCT > 0
        label = "заявке" if s.type == "wall" else ("серии" if s.orders > 1 else "сделке")
        parts = " · ".join(f"{h} мин: {s.rets[h]:+.2f}%" for h in HORIZONS)
        fate = f"\nСудьба заявки: {s.fate or 'стояла до конца'}" if s.type == "wall" else ""
        ser = f" из {s.orders} ордеров" if s.orders > 1 else ""
        return (f"{'✅' if ok else '❌'} <b>{s.sym}: итог по {label} {money(s.usd)}{ser} ({s.who})</b>\n"
                f"Виртуальная {'покупка' if s.sign > 0 else 'продажа'} по {px(s.entry)}: {parts}\n"
                f"За {MAIN_H} мин после комиссии: {main - FEE_PCT:+.2f}% → "
                f"{'цена пошла за крупным игроком' if ok else 'не заработали бы'}{fate}")

    def update_baseline(self, sym, mid, t):
        if not SMART_ENABLED:
            return
        if t - self.last_base[sym] >= BASELINE_EVERY * random.uniform(0.5, 1.5):
            self.last_base[sym] = t
            self.bases.append(Baseline(sym, mid, t))
        done = []
        for b in (b for b in self.bases if b.sym == sym):
            for h in HORIZONS:
                if h not in b.rets and t - b.t0 >= h * 60:
                    if t - b.t0 - h * 60 > MAX_LATE_SEC:
                        b.dead = True
                        break
                    b.rets[h] = (mid - b.entry) / b.entry * 100
            if getattr(b, "dead", False):
                self.bases.remove(b)
                continue
            if len(b.rets) == len(HORIZONS):
                done.append(b)
        for b in done:
            append_csv("baseline.csv", BASE_FIELDS, {"opened": stamp(b.t0), "symbol": sym, "entry": b.entry,
                       **{f"ret_{h}m": round(b.rets[h], 4) for h in HORIZONS},
                       "us_market_open": us_market_open(b.t0)})
            self.bases.remove(b)

    # ---------- experiment result ----------
    def stats_text(self):
        return stats_text()

    def status_text(self):
        L = [f"🔌 Bybit: {'на связи' if self.ws_ok else 'нет связи'} · работаю {ago(self.clock() - self.started)}"]
        for sym, b in self.books.items():
            mid = b.mid()
            L.append(f"  {sym}: {px(mid) if mid else '—'}")
        closed = len(read_csv("signals.csv"))
        L.append(f"Открытых виртуальных позиций: {len(self.open)} · закрыто всего: {closed}")
        fl = sum(self.flickers.values())
        if fl:
            L.append(f"Отброшено мигающих заявок (стояли < {WALL_MIN_LIFE:.0f} с): {fl}")
        if self.open:
            L.append("\nОткрытые позиции (результат в сторону крупного игрока, до комиссии):")
        for s in sorted(self.open, key=lambda x: -x.t0)[:15]:
            L.append("  " + s.line(self.books[s.sym].mid()))
        return "\n".join(L)

    async def daily_summary(self):
        sent = None
        while True:
            await asyncio.sleep(30)
            n = datetime.now(TZ)
            if n.hour == SUMMARY_HOUR and sent != n.date():
                sent = n.date()
                if SMART_ENABLED:
                    await self.send("☀️ Утренняя сводка\n\n" + self.stats_text())
                if self.smc:
                    await self.send(self.smc.stats_text({s: b.mid() for s, b in self.books.items()}))

    async def analysis_loop(self):
        while True:
            await asyncio.sleep(2)
            try:
                await self.tick()
            except Exception as e:
                log.exception("Ошибка анализа: %s", e)

    async def run(self):
        if SMART_ENABLED:
            await self.send(
            "🐋 <b>Бот запущен: ищем умные деньги</b>\n"
            "Слежу за: " + ", ".join(SYMBOLS) + "\n"
            + "\n".join(f"  {s}: заявки от {money(w)} (и в {WALL_MULT:g}+ раз больше соседних), сделки от {money(tr)}"
                        for s, (w, tr) in SYMBOLS.items())
            + f"\nКаждый сигнал проверяю виртуальной позицией через {', '.join(map(str, HORIZONS))} мин.\n"
              "/stats — итоги эксперимента, /status — что сейчас происходит")
        else:
            log.info("Эксперимент с умными деньгами выключен (SMART_MONEY_ENABLED=0)")
        tasks = [self.ws_loop(), self.analysis_loop(), self.tg_commands(), self.daily_summary()]
        if self.smc:
            await self.send(f"📐 SMC на бумажном счёте: депозит ${smc_live.DEPOSIT:,.0f}, риск {smc_live.RISK_PCT:g}% на сделку · /smc")
            tasks.append(self.smc_loop())
        await asyncio.gather(*tasks)

    async def smc_loop(self):
        while True:
            try:
                await self.smc.warmup()
                break
            except Exception as e:
                log.warning("SMC: разогрев не удался: %s — повтор через минуту", e)
                await asyncio.sleep(60)
        await self.smc.hourly_loop()


HELP = ("🐋 Эксперимент: можно ли отследить умные деньги по крупному объёму.\n\n"
        "🧱 заявка — кто-то выставил крупный лимитный ордер\n"
        "💥 сделка — кто-то крупно купил/продал по рынку\n"
        "👻 убрали · 🍽 съели · 🛡 удержала — что стало с заявкой\n"
        "✅/❌ итог — заработали бы, если пойти за крупным игроком\n\n"
        "/stats — итоги и вердикт · /status — текущее состояние · /smc — бумажный счёт SMC")


async def main():
    if not ENV_FOUND:
        log.warning("Файл .env не найден рядом с bot.py — работаю на настройках по умолчанию")
    if DRY_RUN:
        log.warning("Режим DRY_RUN=1 — сообщения идут в терминал, НЕ в Telegram")
    elif not TG_TOKEN or not TG_CHAT_ID:
        log.warning("Нет TG_TOKEN/TG_CHAT_ID — сообщения идут в терминал, НЕ в Telegram")
    else:
        log.info("Telegram: отправляю в чат %s", TG_CHAT_ID)
    async with aiohttp.ClientSession() as s:
        await WhaleBot(s).run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
