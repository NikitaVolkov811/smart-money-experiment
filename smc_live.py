"""
SMC (BOS / CHoCH, entry on the retest) on a paper account: live mode inside the bot.

Rules are the same as in smc_backtest.py:
  • hourly candles; swing high/low = no higher/lower candle for SWING candles on each side
    (confirmed after SWING hours);
  • break = hourly close beyond the last confirmed swing high/low; with the trend it is a BOS, against it a CHoCH;
  • limit entry at the broken level, if the price comes back beyond it by 0.05% within RETEST hours;
  • stop behind the pullback between the swing and the break; target TARGET×risk; breakeven after +1 risk; exit after MAXHOLD h.

Paper account: deposit, risk % per trade, maker/taker fees. Journal: data/smc_trades.csv,
state: data/smc_state.json (survives restarts; gaps while asleep are replayed from 1-minute candles).
"""
import asyncio
import csv
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone

E = os.getenv
ENABLED = E("SMC_ENABLED", "1") == "1"
SWING = int(E("SMC_SWING", "3"))
RETEST = int(E("SMC_RETEST_H", "24"))
TARGET = float(E("SMC_TARGET_R", "2"))
MAXHOLD = int(E("SMC_MAXHOLD_H", "48"))
DEPOSIT = float(E("SMC_DEPOSIT", "1000"))
RISK_PCT = float(E("SMC_RISK_PCT", "1"))
MAX_LEV = float(E("SMC_MAX_LEVERAGE", "5"))
MAKER = float(E("SMC_FEE_MAKER", "0.02")) / 100
TAKER = float(E("SMC_FEE_TAKER", "0.055")) / 100
ALERTS = E("SMC_ALERTS", "1") == "1"
PENETRATE = 0.0005
TZ = timezone(timedelta(hours=float(E("TZ_OFFSET", "9"))))
DATA_DIR = E("DATA_DIR", "data")
CATEGORY = E("CATEGORY", "linear")
KLINE_URL = "https://api.bybit.com/v5/market/kline"
STATE = "smc_state.json"
TRADES = "smc_trades.csv"
FIELDS = ["открыта", "закрыта", "монета", "сигнал", "сторона", "вход", "стоп", "цель", "кол-во", "объём $",
          "выход", "причина", "комиссия $", "результат $", "результат R", "счёт после $"]
log = logging.getLogger("whale")


def stamp(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d %H:%M")


def px(p):
    return f"{p:,.6f}".rstrip("0").rstrip(".") if p < 1 else f"{p:,.2f}"


class Structure:
    """Market structure of one coin over closed hours (same logic as in the backtest)."""

    def __init__(self):
        self.bars = []                  # [t, o, h, l, c]
        self.last_high = self.last_low = None
        self.high_broken = self.low_broken = True
        self.trend = 0
        self.pending = None

    def add_bar(self, bar):
        """Adds a closed hour. Returns a new setup (dict) or None."""
        self.bars.append(bar)
        bars, i, S = self.bars, len(self.bars) - 1, SWING
        t, o, hi, lo, c = bar
        k = i - S
        if k >= S:
            hk, lk = bars[k][2], bars[k][3]
            if all(hk > bars[m][2] for m in range(k - S, k + S + 1) if m != k):
                self.last_high, self.high_broken = (k, hk), False
            if all(lk < bars[m][3] for m in range(k - S, k + S + 1) if m != k):
                self.last_low, self.low_broken = (k, lk), False
        # expiry / break of the pending setup
        p = self.pending
        if p and (i - p["bar"] > RETEST or (c < p["stop"] if p["dir"] > 0 else c > p["stop"])):
            self.pending = None
        new = None
        if self.last_high and not self.high_broken and c > self.last_high[1]:
            self.high_broken = True
            kind = "BOS" if self.trend >= 0 else "CHoCH"
            self.trend = 1
            stop = min(b[3] for b in bars[self.last_high[0]:i + 1])
            lvl = self.last_high[1]
            if 0.2 <= (lvl - stop) / lvl * 100 <= 5:
                new = {"bar": i, "t": t, "dir": 1, "level": lvl, "stop": stop, "kind": kind}
        elif self.last_low and not self.low_broken and c < self.last_low[1]:
            self.low_broken = True
            kind = "BOS" if self.trend <= 0 else "CHoCH"
            self.trend = -1
            stop = max(b[2] for b in bars[self.last_low[0]:i + 1])
            lvl = self.last_low[1]
            if 0.2 <= (stop - lvl) / lvl * 100 <= 5:
                new = {"bar": i, "t": t, "dir": -1, "level": lvl, "stop": stop, "kind": kind}
        if new:
            self.pending = new
        if len(self.bars) > 600:                 # keep a window; shift the indices
            cut = len(self.bars) - 400
            self.bars = self.bars[cut:]
            for name in ("last_high", "last_low"):
                v = getattr(self, name)
                if v:
                    setattr(self, name, (v[0] - cut, v[1]) if v[0] >= cut else None)
            if self.pending:
                self.pending["bar"] -= cut
        return new


class SMCEngine:
    def __init__(self, bot, symbols):
        self.bot, self.symbols = bot, list(symbols)
        self.st = {s: Structure() for s in self.symbols}
        self.positions = {}                     # sym -> dict
        self.equity = DEPOSIT
        self.started = time.time()
        self.last_seen = time.time()
        self.ready = False
        self._load()

    # ---------- storage ----------
    def _path(self, name):
        os.makedirs(DATA_DIR, exist_ok=True)
        return os.path.join(DATA_DIR, name)

    def _load(self):
        p = self._path(STATE)
        if os.path.exists(p):
            try:
                d = json.load(open(p, encoding="utf-8"))
                self.equity = d.get("equity", DEPOSIT)
                self.started = d.get("started", self.started)
                self.last_seen = d.get("last_seen", self.last_seen)
                self.positions = {k: v for k, v in d.get("positions", {}).items() if k in self.symbols}
            except Exception as e:
                log.warning("SMC: не прочитал состояние: %s", e)

    def save(self):
        tmp = self._path(STATE + ".tmp")
        json.dump({"equity": self.equity, "started": self.started, "last_seen": time.time(),
                   "positions": self.positions}, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(tmp, self._path(STATE))

    def _journal(self, row):
        p = self._path(TRADES)
        new = not os.path.exists(p)
        with open(p, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            if new:
                w.writeheader()
            w.writerow(row)

    def trades(self):
        p = self._path(TRADES)
        return list(csv.DictReader(open(p, encoding="utf-8"))) if os.path.exists(p) else []

    # ---------- Bybit data ----------
    async def klines(self, sym, interval, limit=200, start=None, end=None):
        params = {"category": CATEGORY, "symbol": sym, "interval": str(interval), "limit": str(limit)}
        if start:
            params["start"] = str(int(start * 1000))
        if end:
            params["end"] = str(int(end * 1000))
        async with self.bot.s.get(KLINE_URL, params=params, timeout=30) as r:
            j = await r.json(content_type=None)
        if j.get("retCode") != 0:
            raise RuntimeError(j.get("retMsg"))
        rows = [[int(k[0]) // 1000, float(k[1]), float(k[2]), float(k[3]), float(k[4])] for k in j["result"]["list"]]
        return sorted(rows)

    async def warmup(self):
        for sym in self.symbols:
            try:
                rows = await self.klines(sym, 60, 200)
            except Exception as e:
                log.warning("SMC %s: история не загрузилась (%s)", sym, e)
                continue
            now = time.time()
            st = self.st[sym]
            for b in rows:
                if b[0] + 3600 <= now:
                    st.add_bar(b)
            # a setup from history whose retest already happened (or stop was hit) while the bot was not watching is skipped
            p = st.pending
            if p:
                later = [b for b in rows if b[0] > p["t"]]
                for b in later:
                    hit = (b[3] <= p["level"] * (1 - PENETRATE)) if p["dir"] > 0 else (b[2] >= p["level"] * (1 + PENETRATE))
                    broke = (b[3] <= p["stop"]) if p["dir"] > 0 else (b[2] >= p["stop"])
                    if hit or broke:
                        st.pending = None
                        break
        await self.replay_gap()
        self.ready = True
        log.info("SMC: структура восстановлена по %s, счёт $%.2f, открытых позиций %s",
                 ", ".join(self.symbols), self.equity, len(self.positions))

    async def replay_gap(self):
        """The bot was off: check open positions over the gap using 1-minute candles (conservative: stop before target)."""
        gap = time.time() - self.last_seen
        if gap < 120 or not self.positions:
            return
        for sym in list(self.positions):
            try:
                rows = await self.klines(sym, 1, 1000, start=self.last_seen, end=time.time())
            except Exception as e:
                log.warning("SMC %s: не смог разобрать пропуск: %s", sym, e)
                continue
            for t, o, hi, lo, c in rows:
                pos = self.positions.get(sym)
                if not pos:
                    break
                d = pos["dir"]
                if (lo <= pos["sl"]) if d > 0 else (hi >= pos["sl"]):
                    await self.close(sym, pos["sl"], "безубыток" if pos["sl"] == pos["entry"] else "стоп", t, note="пока бот спал")
                elif (hi >= pos["target"]) if d > 0 else (lo <= pos["target"]):
                    await self.close(sym, pos["target"], "цель", t, note="пока бот спал")
                elif t - pos["t_open"] >= MAXHOLD * 3600:
                    await self.close(sym, c, "время", t, note="пока бот спал")
                elif (hi >= pos["be"]) if d > 0 else (lo <= pos["be"]):
                    pos["sl"] = pos["entry"]

    async def hourly_loop(self):
        while True:
            await asyncio.sleep(60)
            if not self.ready:
                continue
            now = time.time()
            for sym in self.symbols:
                st = self.st[sym]
                try:
                    rows = await self.klines(sym, 60, 3)
                except Exception as e:
                    log.warning("SMC %s: свечи: %s", sym, e)
                    continue
                for b in rows:
                    if b[0] + 3600 <= now and (not st.bars or b[0] > st.bars[-1][0]):
                        new = st.add_bar(b)
                        if new and ALERTS and sym not in self.positions:
                            await self.announce_setup(sym, new)
            self.save()

    # ---------- trading ----------
    async def announce_setup(self, sym, s):
        d = s["dir"]
        risk = abs(s["level"] - s["stop"])
        target = s["level"] + d * TARGET * risk
        await self.bot.send(
            f"📐 <b>{sym}: {s['kind']} {'вверх' if d > 0 else 'вниз'}</b> ({'продолжение тренда' if s['kind'] == 'BOS' else 'разворот'})\n"
            f"Пробит уровень {px(s['level'])}. Жду ретест {RETEST} ч для {'покупки' if d > 0 else 'продажи'}\n"
            f"План: стоп {px(s['stop'])} · цель {px(target)} ({TARGET:g}R)")

    async def on_price(self, sym, price, t):
        if not ENABLED or not self.ready or sym not in self.st:
            return
        pos = self.positions.get(sym)
        if pos:
            p = self.st[sym].pending       # as in the backtest: a retest while already in a trade is skipped
            if p and ((price <= p["level"] * (1 - PENETRATE)) if p["dir"] > 0 else (price >= p["level"] * (1 + PENETRATE))):
                self.st[sym].pending = None
            d = pos["dir"]
            if (price <= pos["sl"]) if d > 0 else (price >= pos["sl"]):
                await self.close(sym, price, "безубыток" if pos["sl"] == pos["entry"] else "стоп", t)
            elif (price >= pos["target"]) if d > 0 else (price <= pos["target"]):
                await self.close(sym, pos["target"], "цель", t)
            elif t - pos["t_open"] >= MAXHOLD * 3600:
                await self.close(sym, price, "время", t)
            elif not pos["be_done"] and ((price >= pos["be"]) if d > 0 else (price <= pos["be"])):
                pos["sl"], pos["be_done"] = pos["entry"], True
                if ALERTS:
                    await self.bot.send(f"🔒 {sym}: +1R, стоп перенесён в безубыток ({px(pos['entry'])})")
            return
        p = self.st[sym].pending
        if not p:
            return
        d, lvl = p["dir"], p["level"]
        if (price <= p["stop"]) if d > 0 else (price >= p["stop"]):
            self.st[sym].pending = None              # setup broke before entry
            return
        if (price <= lvl * (1 - PENETRATE)) if d > 0 else (price >= lvl * (1 + PENETRATE)):
            self.st[sym].pending = None
            await self.open(sym, p, t)

    async def open(self, sym, p, t):
        d, entry, stop = p["dir"], p["level"], p["stop"]
        risk_px = abs(entry - stop)
        risk_usd = self.equity * RISK_PCT / 100
        qty = risk_usd / risk_px
        qty = min(qty, self.equity * MAX_LEV / entry)
        pos = {"dir": d, "kind": p["kind"], "entry": entry, "stop": stop, "sl": stop,
               "target": entry + d * TARGET * risk_px, "be": entry + d * risk_px, "be_done": False,
               "qty": qty, "risk_usd": qty * risk_px, "t_open": t, "fee_in": qty * entry * MAKER}
        self.positions[sym] = pos
        self.save()
        if ALERTS:
            await self.bot.send(
                f"🟢 <b>{sym}: вход в {'ЛОНГ' if d > 0 else 'ШОРТ'}</b> по {px(entry)} ({p['kind']}, ретест)\n"
                f"Объём ${qty * entry:,.0f} · риск ${qty * risk_px:,.2f} ({RISK_PCT:g}% счёта)\n"
                f"Стоп {px(stop)} · цель {px(pos['target'])}")

    async def close(self, sym, price, why, t, note=""):
        pos = self.positions.pop(sym)
        d, qty = pos["dir"], pos["qty"]
        fee_out = qty * price * (MAKER if why == "цель" else TAKER)
        fees = pos["fee_in"] + fee_out
        pnl = qty * (price - pos["entry"]) * d - fees
        r = pnl / pos["risk_usd"] if pos["risk_usd"] else 0
        self.equity += pnl
        self._journal({"открыта": stamp(pos["t_open"]), "закрыта": stamp(t), "монета": sym, "сигнал": pos["kind"],
                       "сторона": "лонг" if d > 0 else "шорт", "вход": pos["entry"], "стоп": pos["stop"],
                       "цель": round(pos["target"], 6), "кол-во": round(qty, 6), "объём $": round(qty * pos["entry"], 2),
                       "выход": round(price, 6), "причина": why + (f" ({note})" if note else ""),
                       "комиссия $": round(fees, 2), "результат $": round(pnl, 2), "результат R": round(r, 2),
                       "счёт после $": round(self.equity, 2)})
        self.save()
        if ALERTS:
            icon = "✅" if pnl > 0 else ("➖" if abs(r) < 0.1 else "❌")
            await self.bot.send(
                f"{icon} <b>{sym}: выход ({why})</b>{' — ' + note if note else ''}\n"
                f"{'Лонг' if d > 0 else 'Шорт'} {px(pos['entry'])} → {px(price)} · {pnl:+,.2f}$ ({r:+.2f}R), комиссия ${fees:.2f}\n"
                f"Счёт: ${self.equity:,.2f} ({(self.equity / DEPOSIT - 1) * 100:+.2f}% с начала)")

    # ---------- report ----------
    def stats_text(self, prices=None):
        tr = self.trades()
        L = [f"📐 <b>SMC на бумажном счёте</b> (1 ч, BOS/CHoCH, ретест, цель {TARGET:g}R)",
             f"Счёт: ${self.equity:,.2f} из ${DEPOSIT:,.0f} ({(self.equity / DEPOSIT - 1) * 100:+.2f}%) · "
             f"с {stamp(self.started)}"]
        if tr:
            pnl = [float(x["результат $"]) for x in tr]
            rr = [float(x["результат R"]) for x in tr]
            wins = sum(x > 0 for x in pnl)
            L.append(f"Сделок: {len(tr)} · в плюсе {wins} ({wins / len(tr) * 100:.0f}%) · в среднем {sum(rr) / len(rr):+.2f}R")
            for kind in ("BOS", "CHoCH"):
                k = [float(x["результат R"]) for x in tr if x["сигнал"] == kind]
                if k:
                    L.append(f"  {kind}: {len(k)} сделок, в среднем {sum(k) / len(k):+.2f}R")
        else:
            L.append("Закрытых сделок пока нет.")
        L.append("Ожидание по истории за год: ~29% в плюсе, около 0R в среднем (как у случайного входа)")
        if self.positions:
            L.append("\nОткрытые позиции:")
            for sym, p in self.positions.items():
                now = (prices or {}).get(sym)
                cur = f", сейчас {(now - p['entry']) * p['dir'] / abs(p['entry'] - p['stop']):+.2f}R" if now else ""
                L.append(f"  {sym} {'лонг' if p['dir'] > 0 else 'шорт'} {px(p['entry'])} · стоп {px(p['sl'])} · "
                         f"цель {px(p['target'])}{cur}")
        waiting = [f"{s} ({p['kind']} {'↑' if p['dir'] > 0 else '↓'} {px(p['level'])})"
                   for s, st in self.st.items() if (p := st.pending) and s not in self.positions]
        if waiting:
            L.append("Ждут ретеста: " + ", ".join(waiting))
        if len(tr) < 50:
            L.append(f"\n⚠️ {len(tr)} сделок — это ещё случайность. Выводы — от 100+ сделок (недели, не дни).")
        return "\n".join(L)
