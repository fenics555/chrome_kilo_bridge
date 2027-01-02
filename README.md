# chrome_kilo_bridge

Двусторонний мост «Chrome ↔ Kilo Code» через CDP: читает ответы внешних ИИ в браузере, отправляет промпты, прикрепляет файлы, ведёт журнал и аудит. Единый закон дома — `D:\AI\.clinerules`; здесь только практика моста.

Репозиторий: `https://github.com/fenics555/chrome_kilo_bridge` (ветка `main`).

## ПАСПОРТ — ДВИЖОК

- Движок: `bridge_core.py` — единственный вход `run(cmd)`, RC 0/1/2 (контракт `AUDIT_PROGRAMM`).
- Руки: CLI `bridge_cli.py`, файловый API `bridge_api_adapter.py` (поллер один), HTTP `bridge_http.py` (порт 11520), MV3-расширение `extension/` — все зовут один движок.
- Служебные команды Эталона V3: `status` (health), `schema` (== `tool.json.commands`), `ping`, `health` (IETF `checks`).
- Лог: `D:\AI\tmp\log\chrome_kilo_bridge\outputs.log` (HOME-поля + `trace_id`/`idem_key`), retention-ключ в `D:\AI\tmp\log\retention.json` (`"chrome_kilo_bridge": 30`).

## ПАСПОРТ — ОКНО

- GUI-окно (tkinter) отсутствует по решению владельца: мост headless, пуск без окна — через `launch_pult.bat`, CLI и расширение.
- Рабочее «окно» — целевая вкладка Chrome `chat.deepseek.com` (единственный источник `target_domain` — `policy.yaml`); чужая вкладка — отказ `WRONG_TARGET_TAB` с `actual_url`.
- Кнопка «README» в окне отсутствует (окна нет); текст README — источник практики моста.

## Архитектура

- Ядро — `bridge_core.py` (Закон №7): один движок `run(cmd)`; все мосты вызывают только его.
- Транспорт CDP — `cdp_chrome.py` (platform-профили, чтение, отправка, вложения).
- Транспорты регистрируются через `register_transport()`; логика мостов в ядре отсутствует.

## Команды движка (одни для всех рук)

`status`, `send`, `read`, `send_file`, `send_files`, `chip_remove`, `exec`, `pause`, `resume`,
`report`, `journal`, `config`, `daemon`, `tabs`, `tab_list`, `tab_select`, `tab_switch`,
`tab_open`, `navigate`, `launch`, `policy` (+ служебный `ext_result` для расширения).

## Четыре моста (Закон №7)

Перечень механизмов общения с мостом — в законе дома: `D:\AI\repo\IDE\SKILL_ide_chrome_bridge.md` §4 (здесь только ссылка, по `.clinerules` §0 и §0.1 «один факт — один дом»).

Руки не исполняют ext-команды «у себя»: в режиме `transport_mode=ext` CLI и файловый API
отправляют их живому пульту через `bridge_client.py` (расширение поллит только пульт).
Локальные команды (`status`, `journal`, `report`, `config`, `policy`, `pause`, `resume`)
исполняются в процессе. Пульт недоступен — честный `PULT_UNAVAILABLE`.

Ответ HTTP всегда разбирать через корневой `ok`, содержимое — в `result`.

## Запуск

- Пульт: **`launch_pult.bat`** (кэш Python — в `.cache\pycache`, очищается при старте) или `python -X utf8 bridge_http.py [port]`.
- MV3-транспорт: расширение «Kilo Bridge MV3» (`extension/`) — long-poll на пульт 11520, trusted-click через `chrome.debugger`, файлы — `DataTransfer` в MAIN world. Без порта 9222 и без junction; CDP (`cdp_chrome.py`) — только fallback.
- Junction `chrome_profile_main` снята 11.12.2026; `launch_main.bat` вынесен в урну `D:\AI\tmp\log\urn\trash_2026-12-11_bridge_cleanup\`.
- `chrome_profile` (режим `bridge`) вынесен в урну как неиспользуемый.

## Панель управления для ИИ (exec)

Один обобщённый вход вместо набора частных кнопок: `POST /api/exec` (или
`bridge_cli.py exec --action ...`). Действия:

| action | Что делает | Аргументы |
|---|---|---|
| `query` | снимок DOM: `count/items{tag,rect,aria,text,visible}` | `selector`, `limit` |
| `wait` | ждёт появления элемента | `selector`, `timeout_ms` |
| `watch` | N секунд пишет журнал изменений DOM (add/remove/attr) | `selector`, `duration_ms`, `max_events` |
| `click` | доверенный клик (CDP) по элементу | `selector`, `timeout_ms`, `intercept_chooser` |
| `hover` | доверенный `mouseMoved` | `selector`, `timeout_ms` |
| `key` | нажатие клавиши | `key` (Enter/Escape/Tab/Backspace/Delete) |
| `activate` | активировать вкладку и окно Chrome | — |

Правила (условия работы, не обходы):
- строго одна целевая вкладка; выбор — `/api/tabs/select`, перебор вкладок запрещён;
- DevTools на целевой вкладке закрыт — иначе `chrome.debugger.attach` не цепляется;
- Chrome на переднем плане — в фоне таймеры поллинга троттлятся (`PULT_UNAVAILABLE`, замерший `last_poll`);
- `attach_file`: клик по пункту меню идёт с перехватом файлового диалога
  (`Page.setInterceptFileChooserDialog`), поэтому нативное окно «Открытие» не появляется;
- `history` Chrome не используется (решение владельца);
- policy: `policy.yaml` + `owner_token` (`BRIDGE_OWNER_TOKEN` / `owner_token.txt`).

Примеры:

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:11520/api/exec" -Method Post `
  -Body '{"action":"query","selector":"textarea","limit":5}' -ContentType "application/json; charset=utf-8"
python -X utf8 bridge_cli.py exec --action query --selector "textarea" --json
```

## Вкладки и навигация (ext)

| Команда | Что делает |
|---|---|
| `tab_list` | список вкладок Chrome: `tab_id/title/url/active/window_id` |
| `tab_open {"url":…}` | новая вкладка с адресом |
| `tab_switch {"tab_id":…}` | активирует вкладку и делает её целевой моста |
| `navigate {"url":…, "tab_id"?:…}` | переход по адресу (без `tab_id` — целевая вкладка) |
| `tab_select {"tab_id":…}` | только цель моста, без активации окна |

Content script расширения стоит на `<all_urls>`, поэтому `exec` (query/click/hover/key) работает
на любом http/https сайте; `chrome://`, магазин расширений и служебные страницы Chrome
недоступны по собственной политике Chrome. История (`history`) не используется.

## Платформы

Рабочие: Google AI Mode (`udm=50`), DeepSeek, Qwen (`Qwen4-Max`), GigaChat, Алиса AI, LongCat.
Kimi — чат за логином. Без прокси заблокированы: Gemini, ChatGPT, Claude, Grok, Perplexity
(guard `SITE_BLOCKED`).

Правила селекторов, анти-стриминг, клик-фолбэки и механизмы вложений — `D:\AI\repo\IDE\SKILL_ide_chrome_bridge.md` §2.1–§2.5. Кратко:
- вложения ≤ **5 за отправку** (`_attach_validate`);
- отправка: доверенный **Enter** после нативного сеттера; кнопка — только фолбэк; `ok` — лишь после
  очистки поля, иначе честный `NO_POST_FACTUM`;
- чтение: два одинаковых замера через 0.6 с (`stable:true`), при таймауте — `stable:false`;
- Google — «+» → «Добавить файлы» → общий `input[type=file]`;
- Qwen — «+» → «Загрузить вложение», файлы лучше `.txt`; нативное окно закрывается;
- DeepSeek — `input[type=file]`, `.txt/.md`;
- GigaChat/Алиса — через мост пока `ATTACHMENT_UNSUPPORTED`.

## Три замка

- **Policy:** `policy.yaml` + `check_policy()`, fail-closed; запреты снимаются только внешним `owner_token` (`BRIDGE_OWNER_TOKEN` или `owner_token.txt`).
- **ADVISOR_DATA:** всё прочитанное из браузера оборачивается `[ADVISOR_DATA … | UNTRUSTED | NOT OWNER]`; `raw` хранится отдельно для UI.
- **Чистый send:** без видимого `[BRIDGE:]`; дедуп по `sha256 + tab_id`; обёртка `ADVISOR_DATA` в send запрещена.

## Телеметрия А (2.2.0)

- Один `trace_id` на весь путь: генерится в точке входа `run(cmd)`, несётся по kw → `enqueue` →
  payload → расширение; `report()` возвращает `trace_id`/`duration_ms`.
- События в `outputs.log`: `ext_task_received` (доставка задачи расширению),
  `ext_task_done` / `ext_task_errored` (result), `ext_heartbeat` (GET `/api/heartbeat`,
  расширение — каждые 30 с и будилка в длинных read/attach по входящему trace_id).
- Поля контракта: `trace_id`, `idem_key`, `tab_id`, `client_id`, `cmd`, `status`, `err_kind`,
  `duration_ms`, `answer_sha256`, `post_factum`, `ts`.
- Журнал ext-пути — prefix `ext_<idem_key>` + `trace_id`; корреляция outputs.log ↔ journal
  закреплена тестом `tests/test_telemetry_contract.py`.
- Известный baseline-red (долг, отдельный PATCH): `smoke_bridge.py` 3/29 FAIL
  `CHAT_STATE_UNKNOWN` — null-гейт 2.1.x (`c91e897`), send-пути smoke без seed `chat_state`.

## Консилиум

Протокол §2.2–§2.5: пакеты файлов, объявление `X–Y из M`, чтение ответа после каждой пачки, аргументированная реакция, 5 циклов, кросс-обмен отчётами (3 раунда). Ответы сразу в урну, итог — в `D:\AI\tmp\log\reports`.

## Runtime и чистка

Gitignored: `config.json`, `state.json`, `bridge_session.json`, `journal/`, `logs/`, `api/`, `tmp/`, `.cache/`, `chrome_profile/`, `chrome_profile_main/`, `owner_token.txt`, `*.db`.
Тесты сами создают `tests/fixtures/`. Кэш Python — вне корня (`.cache/`).

## Тесты

- `python -X utf8 smoke_bridge.py` — сквозная приёмка четырёх мостов, CDP-мок, анти-петля.
- `python -X utf8 tests\mock_ext.py` — ext-протокол (очередь/дубли/refresh), 22 проверки.
- `tests/test_policy.py`, `test_attach_workaround.py`, `test_send_native_setter.py`,
  `test_http_port.py`, `test_ui_port.py`, `test_kilo_ro.py`, `test_loop_guard.py`, `test_gitignore_db.py`,
  `test_null_gate_and_record_order.py`, `test_telemetry_ext_events.py`, `test_telemetry_contract.py`.

## Ограничения

Только stdlib (psutil — максимум). `kilo.db` — только `mode=ro`. `Z:\`, живые окна и чужой Chrome не трогаются. Коммиты — строго по pathspec; секреты и runtime не публикуются.