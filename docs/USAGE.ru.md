# Как запустить (по-русски)

## Бот
```
pip install -r requirements.txt
скопировать .env.example в .env, вписать TG_TOKEN и TG_CHAT_ID
python bot.py
```
Первый раз удобно запустить с `DRY_RUN=1`: всё будет печататься в консоль.
Токен берётся у @BotFather, свой id — у @userinfobot. **Файл `.env` никому не показывать и не загружать в GitHub** (он уже в `.gitignore`).

Что делает бот:
- **Умные деньги** (`SMART_MONEY_ENABLED=1`): следит за стаканом и лентой Bybit, на каждую крупную заявку (🧱) или сделку (💥) открывает виртуальную позицию, замеряет результат через 5/15/60 мин и сравнивает со случайными входами («монетка»).
- **SMC на бумажном счёте** (`SMC_ENABLED=1`): BOS/CHoCH на часовых свечах, вход на ретесте, стоп за откатом, цель 2R, безубыток на 1R, выход через 48 ч. Депозит $1000, риск 1%, комиссии Bybit. Если ноутбук спал, открытые позиции разбираются по минутным свечам.

Команды в Telegram: `/stats`, `/status`, `/smc`, `/help`. Утренняя сводка в 9:00.
Журналы лежат в `data/`: `signals.csv`, `baseline.csv`, `smc_trades.csv`. Их можно открыть в Excel или Google Sheets.
Итоги в терминале, пока бот работает: `python stats.py`.

## Исследования
Все скрипты запускаются из корня репозитория. Исторические данные скачиваются один раз в `history/`.

| Команда | Что проверяет |
|---|---|
| `python research/explore.py` | разрезы журнала живого бота по 9 признакам |
| `python research/absorb.py --source binance` | поглощение и «скрытого игрока» по сделкам |
| `python research/precursor.py --days 180` | следы перед резкими движениями и обратную проверку |
| `python research/smc_backtest.py` | SMC за год против случайных входов, фильтр 4 ч, ретест или вход сразу |
| `python research/stop_hunt.py` | тест 2: охота за стопами |
| `python research/stale_test.py` | тест 3: отмена устаревшего сетапа |
| `python research/bos_now_test.py` | тест 4: вход сразу на пробое BOS, BNB/XRP/DOGE |
| `python research/bos_now_test.py --symbols BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,XRPUSDT,DOGEUSDT --end 2025-12-06` | тест 5: прошлый год |
| `python research/filters_test.py --filter sweep` (`strength`, `fvg`) | тест 6: фильтры |

R и проценты в бэктестах считаются после комиссии 0.11% на сделку.
