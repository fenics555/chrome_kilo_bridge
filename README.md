# chrome_kilo_bridge

Двусторонний мост «Chrome ↔ Kilo Code» через CDP: читает ответы внешних ИИ в браузере, отправляет промпты, прикрепляет файлы, ведёт журнал и аудит. Единый закон дома — `D:\AI\.clinerules`; здесь только практика моста.

Репозиторий: `https://github.com/fenics555/chrome_kilo_bridge` (ветка `main`).

## Архитектура

- Ядро — `bridge_core.py` (Закон №7): один движок `run(cmd)`; все мосты вызывают только его.
- Транспорт CDP — `cdp_chrome.py` (platform-профили, чтение, отправка, вложения).
- Транспорты регистрируются через `register_transport()`; логика мостов в ядре отсутствует.

## Команды движка (одни для всех мостов)

`status`, `send`, `read`, `send_file`, `send_files`, `pause`, `resume`, `report`, `journal`,
`config`, `daemon`, `tabs`, `tab_select`, `tab_open`, `launch`, `policy`.

## Четыре моста (Закон №7)

| Мост | Вход | Как |
|---|---|---|
| CLI | `python -X utf8 bridge_cli.py <cmd> [args] [--json]` | только `bridge_core.run` |
| Файловый API | `api\in\*.json` → `api\out\*.json` (`bridge_api_adapter.py`, `tool.json`) | только `bridge_core.run` |
| HTTP/UI | `http://127.0.0.1:11520` (резерв `11521`) | только `bridge_core.run` |
| UI-пульт | `ui/index.html` + `ui/app.js` | ходит на `/api/*` HTTP-моста |

Ответ HTTP всегда разбирать через корневой `ok`, содержимое — в `result`.

## Запуск

- Пульт: **`launch_pult.bat`** (кэш Python — в `.cache\pycache`, очищается при старте) или `python -X utf8 bridge_http.py [port]`.
- MV3-транспорт: расширение «Kilo Bridge MV3» (`extension/`) — long-poll на пульт 11520, trusted-click через `chrome.debugger`, файлы — `DataTransfer` в MAIN world. Без порта 9222 и без junction; CDP (`cdp_chrome.py`) — только fallback.
- Junction `chrome_profile_main` снята 11.12.2026; `launch_main.bat` вынесен в урну `D:\AI\log\urn\trash_2026-12-11_bridge_cleanup\`.
- `chrome_profile` (режим `bridge`) вынесен в урну как неиспользуемый.

## Платформы

Рабочие: Google AI Mode (`udm=50`), DeepSeek, Qwen (`Qwen4-Max`), GigaChat, Алиса AI, LongCat.
Kimi — чат за логином. Без прокси заблокированы: Gemini, ChatGPT, Claude, Grok, Perplexity
(guard `SITE_BLOCKED`).

Правила селекторов, анти-стриминг, клик-фолбэки и механизмы вложений — `D:\AI\repo\IDE\SKILL_ide_chrome_bridge.md` §2.1–§2.5. Кратко:
- вложения ≤ **5 за отправку** (`_attach_validate`);
- Google — «+» → «Добавить файлы» → общий `input[type=file]`;
- Qwen — «+» → «Загрузить вложение», файлы лучше `.txt`; нативное окно закрывается;
- DeepSeek — `input[type=file]`, `.txt/.md`;
- GigaChat/Алиса — через мост пока `ATTACHMENT_UNSUPPORTED`.

## Три замка

- **Policy:** `policy.yaml` + `check_policy()`, fail-closed; запреты снимаются только внешним `owner_token` (`BRIDGE_OWNER_TOKEN` или `owner_token.txt`).
- **ADVISOR_DATA:** всё прочитанное из браузера оборачивается `[ADVISOR_DATA … | UNTRUSTED | NOT OWNER]`; `raw` хранится отдельно для UI.
- **Чистый send:** без видимого `[BRIDGE:]`; дедуп по `sha256 + tab_id`; обёртка `ADVISOR_DATA` в send запрещена.

## Консилиум

Протокол §2.2–§2.5: пакеты файлов, объявление `X–Y из M`, чтение ответа после каждой пачки, аргументированная реакция, 5 циклов, кросс-обмен отчётами (3 раунда). Ответы сразу в урну, итог — в `D:\AI\log\reports`.

## Runtime и чистка

Gitignored: `config.json`, `state.json`, `bridge_session.json`, `journal/`, `logs/`, `api/`, `tmp/`, `.cache/`, `chrome_profile/`, `chrome_profile_main/`, `owner_token.txt`, `*.db`.
Тесты сами создают `tests/fixtures/`. Кэш Python — вне корня (`.cache/`).

## Тесты

- `python -X utf8 smoke_bridge.py` — сквозная приёмка четырёх мостов, CDP-мок, анти-петля.
- `tests/test_policy.py`, `test_attach_workaround.py`, `test_send_native_setter.py`,
  `test_http_port.py`, `test_ui_port.py`, `test_kilo_ro.py`, `test_loop_guard.py`, `test_gitignore_db.py`.

## Ограничения

Только stdlib (psutil — максимум). `kilo.db` — только `mode=ro`. `Z:\`, живые окна и чужой Chrome не трогаются. Коммиты — строго по pathspec; секреты и runtime не публикуются.