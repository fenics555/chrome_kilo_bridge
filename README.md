# chrome_kilo_bridge — V1

Двусторонний мост «Chrome ↔ Kilo Code»: читает чат в Chrome по CDP, передаёт промпт в окно Kilo Code (Win32), сторожит цикл. Единый закон — `D:\AI\.clinerules`; здесь только практика моста.

Ядро — `bridge_core.py` (Закон №7): один движок `run(cmd)`, все мосты вызывают только его; транспорты — через `register_transport()`. Логика мостов в ядре отсутствует.

## Команды движка (одни для всех мостов)

`status`, `send`, `read`, `pause`, `resume`, `report`, `journal`, `config`, `daemon`, `tabs`, `tab_select`, `launch`.
Параметры: `--text`, `--reason`, `--limit`, `--port`, `changes` (для `config`).

## Четыре моста (Закон №7)

| Мост | Вход | Как |
|---|---|---|
| CLI | `python -X utf8 bridge_cli.py <cmd> [args] [--json]` | только `bridge_core.run` |
| Файловый API | `api\in\*.json` → `api\out\*.json` (`bridge_api_adapter.py`, `tool.json`) | только `bridge_core.run`; запись настроек — только через `_validate_settings`/`save_config` |
| HTTP/UI | `http://127.0.0.1:11520` (`bridge_http.py`), `GET /` → пульт `ui/index.html` | только `bridge_core.run` |
| UI-пульт | `ui/index.html` + `ui/app.js` (5 секций: статус, вкладки, отправка, журнал, фильтры) | ходит на `/api/*` HTTP-моста |

## Порты

- **11520** — HTTP/UI-пульт (живой); тесты используют 11523, чтобы не мешать.
- **9222** — CDP Chrome моста; тесты используют CDP-мок на 11522 (`tests/mock_cdp.py`).
- Живые инстансы Chrome (в т.ч. Playwright-MCP на pipe) не трогаются: `launch` поднимает только свой изолированный профиль, и только если порт свободен.

## Изолированный профиль Chrome

`launch` запускает `chrome.exe --remote-debugging-port=9222 --user-data-dir=chrome_profile` (свой профиль, `config.json:chrome_profile`). Чужой инстанс не трогается (`already_running`).

## Dry-run, пауза, анти-петля

- `dry_run` по умолчанию: симуляция тиков, реальные окна/Chrome не трогаются; Win32-передача (`kilo_bridge.py`) — dry-run, живой `kilo.db` только `mode=ro`.
- Пауза: при заполнении окна ≥ `pause_pct` (85%) и при явном вопросе/просьбе подтвердить (`detect_question`) — мост ничего не отправляет вслепую (§1.6).
- Анти-петля (§4.7): тот же хеш или тот же провал дважды = guard + пауза; текст с сигнатурой `[BRIDGE:]` — эхо, не пересылается обратно (`skip`/отказ send); лимит `max_exchanges_per_min` (debounce).
- Журнал передач: `journal/sent.jsonl`; мягкий лог: `home_log`, иначе `logs/bridge.jsonl`; кириллица — UTF-8.

## Тесты

- `python -X utf8 smoke_bridge.py` — сквозная приёмка всех 4 мостов (Закон №7): CLI, файловый API (сверка `schema()` с `tool.json`), HTTP (11523), UI (маркеры секций + сверка путей `app.js` с маршрутами), CDP-мок (11522), анти-петля/эхо, step-finish-детект на фикстуре `tests/fixtures/kilo_test.db`. Всё изолировано в `tests/fixtures/smoke_sandbox/`, живые `config.json`/`state.json` не пишутся. Итог: `SMOKE OK` / `SMOKE FAIL` (exit 1 при FAIL).
- `tests/test_http_port.py`, `tests/test_loop_guard.py`, `tests/test_ui_port.py`, `tests/test_kilo_ro.py`.

## Ограничения

- Только stdlib (psutil — максимум внешних). Без `websockets`, `pywinauto`, `uiautomation`, CDN.
- `kilo.db` — только чтение (`mode=ro`), никаких write-транзакций.
- `Z:\`, `D:\AI\tools\agent\*`, `D:\AI\repo\*`, живые окна и реальный Chrome — не трогать.
- Любая запись настроек — только единая валидация `_validate_settings` (Закон Четырёх Мостов §).
