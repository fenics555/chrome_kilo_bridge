# PLAN_BRIDGE — автономный двусторонний мост «Chrome ↔ Kilo Code»
Задача 09.12.2026, `[START: dir=D:\AI\tools\chrome_kilo_bridge, mode=ПОШАГОВО+ДИСПЕТЧЕР]`.
Папка изолирована, свой git (`git init` выполнен 09.12.2026). В `D:\AI\tools\.gitignore` добавлен `chrome_kilo_bridge/` (строки 43–44, проверено Select-String).

## 1. Результаты живой разведки (09.12.2026)

**ФАКТ (свежие цитаты):**
- Chrome запущен (PID 12796, обычный профиль) — в командной строке НЕТ `--remote-debugging-port`.
- Порт 9222: `Test-NetConnection 127.0.0.1:9222 → TcpTestSucceeded=False`.
- Instance Playwright-MCP (PID 20200) использует `--remote-debugging-pipe` (pipe, не TCP-порт), профиль `ms-playwright-mcp\mcp-chrome-4e31e20`.
- Окна с заголовками: `chrome` — «АГЕНТ v16 — витрина дома (порт 8765) - Google Chrome» (PID 20200); `Code` — «AI - Visual Studio Code [Администратор]» (PID 16584).
- `kilo.db` = `C:\Users\User\.local\share\kilo\kilo.db` существует. Схема (ro, `PRAGMA`): `session(id, parent_id, title, model, tokens_input, tokens_output, tokens_cache_read, time_updated, ...)`, `message(id, session_id, time_created, data)`, `part(id, message_id, session_id, time_created, data)`, `event(aggregate_id, seq, type, data)`. Часть типа `step-finish` содержит `tokens` и `time` — маркер завершения хода.
- Формула окна (по `IDE\SKILL_ide_window_measure.md` §2): `% = (tokens.input + tokens.cache.read) / limit.context`; `kilo.jsonc` §80–81: `"limit": { "context": 262144 }` — совпадает с целевым окном 256K.
- Python: доступны только stdlib + `psutil`. `websockets`, `requests`, `pywinauto`, `uiautomation` — НЕТ.

**ПРЕДПОЛОЖЕНИЕ:** мост читает чат в Chrome через CDP; вкладка чата определяется по URL/title-паттерну (какой именно чат — см. вопрос владельцу).

**РЕШЕНО владельцем (10.12.2026):**
- Целевая вкладка: универсальный фильтр по URL/заголовку (по умолчанию `gemini.google.com|aistudio|deepseek`) + ручной выбор любой открытой вкладки из списка в веб-пульте (`http://127.0.0.1:11520/`).
- Зависимости: только Python stdlib (собственный RFC-6455 WebSocket-клиент для CDP, нативный Win32/PowerShell для вставки в окно Kilo Code); внешние библиотеки не ставить.
- Chrome: отдельный профиль моста `--remote-debugging-port=9222 --user-data-dir=D:\AI\tools\chrome_kilo_bridge\chrome_profile`, основной браузер не трогать.

## 2. Архитектура (Закон №7 — Четыре Моста: CLI + HTTP + API-файл + UI)

| Модуль | Роль |
|---|---|
| `cdp_chrome.py` | CDP-клиент: подключение к порту 9222 (выделенный Chrome моста: `--remote-debugging-port=9222 --user-data-dir=chrome_kilo_bridge\profile`) или fallback к pipe-инстансу; поиск чат-вкладки по title/url; `read_last_assistant()`; `send_message(text)` с Enter только после проверки фокуса и отсутствия «печатается»-состояния |
| `kilo_bridge.py` | Ядро: чтение `kilo.db` строго `mode=ro`; детект завершения хода (новый `step-finish` / event-событие); извлечение финального текста последнего assistant-сообщения и футера `[НОГА: ...]`; вставка промпта в поле ввода VS Code/Kilo через UI-автоматизацию (pywinauto или SendInput), защита от потери фокуса (проверка foreground перед Enter) и дублей (хеш отправленного + журнал `sent.jsonl`) |
| `bridge_daemon.py` | Сторож цикла: односторонние очереди (Kilo→Chrome и Chrome→Kilo), debounce, таймауты, анти-петля (повтор того же текста/действия = стоп по §4.7), пауза на ключевом вопросе |
| `bridge_ui.py` | Веб-пульт на порту 11520: статус моста, лента событий, кнопки Пауза/Continue, ручной промпт, журнал |
| `bridge_cli.py` | CLI-мост: `status`, `send`, `read`, `pause`, `resume`, `report` |
| `chrome_kilo_bridge_api_adapter.py` + `tool.json` | Файловый API-мост по закону дома |

**Пауза на ключевых вопросах:** если финальный ответ содержит явный запрос решения/утверждения (« Ready», «подтвердите», «вопрос»), мост НЕ отправляет ничего вслепую: ставит `PAUSE`, пишет в лог и поднимает сигнал в `/plm/`-витрине и UI-пульте (11520), ждёт слова владельца.

**Защита от зацикливания:**
- зеркало эха: сообщение, созданное мостом, имеет сигнатуру `[BRIDGE:]` — ответ на собственный промпт не пересылается обратно;
- лимит: не более N обменов/мин, стоп при 2 одинаковых провалах (§4.7);
- окно Kilo: замер по формуле скилла; ≥80% мост останавливает отправку и требует handover (порог 85% из ТЗ);
- `kilo.db` только `mode=ro`, никаких write-транзакций.

**Интеграция с `home_log.py`:** мягкая, через `try/except ImportError` — при недоступности пишет в собственный `logs\bridge.jsonl`; кириллица — UTF-8.

## 3. Автотесты
- `tests/test_cdp.py` — мок-вкладка Chrome (локальная HTML-страница с чат- DOM) через CDP-порт моста: read/send/pause на моке, без реального чата;
- `tests/test_kilo_ro.py` — копия `kilo.db` в `PROBA` (ro-формula, step-finish-парсер);
- `tests/test_loop_guard.py` — эхо-детектор и счётчик повторов;
- `tests/test_ui_port.py` — HTTP-проба 11520 (статус + лента);
- смоук всех четырёх мостов по Закону №7.

## 4. Вопросы владельцу — закрыты (10.12.2026)
1. Вкладка — фильтр по URL/title (см. §1 РЕШЕНО) + выбор в пульте 11520.
2. Зависимости — только stdlib.
3. Свой профиль на 9222 — разрешён.

## 5. Стоп-лист
- `Z:\` не трогать; `D:\AI\tools\agent\*` и `D:\AI\repo\*` не трогать (кроме разрешённой строки в `ЭСТАФЕТЫ\PLAN_AGENT_EVOLUTION.md`);
- `kilo.db` — только `mode=ro`;
- кириллица в консоль не передавать; правка ≤5 КБ уникальным якорем; после правки — проверка;
- массовые правки — только dry-run + git diff.

## 6. Этапы сборки (ночной конвейер, 09.12.2026)

Решения владельца на §4: (1) вкладка — универсальный фильтр URL/заголовка (`gemini.google.com|aistudio|deepseek`) + выбор из списка в UI на 11520; (2) транспорт — только stdlib: Win32/ctypes (`SetForegroundWindow`, `Set-Clipboard`, SendInput Ctrl+V/Enter) + RFC-6455 поверх `socket`; (3) изолированный Chrome-профиль на 9222 с `--user-data-dir=chrome_profile` — разрешено.

- [x] ✅ E0 — разведка: папка + свой git, схема `kilo.db` (`recon_kilo_db.py`), Python = stdlib + psutil
- [x] ✅ E1 — ядро `bridge_core.py`: конфиг/пути, журнал `sent.jsonl`, эхо-сигнатура `[BRIDGE:]`, детект вопроса/утверждения, замер окна, мягкий `home_log`; `tool.json`
- [x] ✅ E2 — `cdp_chrome.py`: CDP `127.0.0.1:9222` (`/json/list` + stdlib WebSocket), фильтр вкладок, `read_last_assistant()`, `send_message()`, старт изолированного профиля
- [x] ✅ E3 — `kilo_bridge.py`: `kilo.db` `mode=ro`, детект `step-finish`, извлечение финального отчёта и `[НОГА: ...]`, безопасная передача в окно Kilo Code (фокус/дубли/пауза 85%)
- [x] ✅ E4 — `bridge_daemon.py` + `bridge_http.py` (порт 11520) + `bridge_api_adapter.py` + `bridge_cli.py` — все вызывают один движок E1
- [x] ✅ E5 — `ui\index.html` + `ui\app.js` — веб-пульт на `http://127.0.0.1:11520/`
- [x] ✅ E6 — `smoke_bridge.py` (мок CDP + тестовая `kilo.db`, все 4 моста) + `README.md` + финальный коммит

