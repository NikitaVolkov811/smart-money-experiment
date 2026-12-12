"""
Experiment results in the terminal. Can be run at any time,
even while the bot is running (in a second terminal):

    python stats.py
"""
import json
import os
import re
import time

import bot

print(re.sub(r"</?b>", "", bot.stats_text()))

path = os.path.join(bot.DATA_DIR, bot.OPEN_FILE)
if os.path.exists(path):
    d = json.load(open(path, encoding="utf-8"))
    sigs = [bot.Signal.from_dict(x) for x in d.get("signals", [])]
    mids = d.get("mids", {})
    age = time.time() - d.get("saved", 0)
    print(f"\n⏳ Открытые позиции ({len(sigs)}), результат в сторону крупного игрока, до комиссии"
          f" · данные {int(age)} с назад:")
    for s in sorted(sigs, key=lambda x: -x.t0):
        print("  " + s.line(mids.get(s.sym)))
    if age > 60:
        print("  ⚠️ Файл давно не обновлялся — бот, похоже, не запущен")
