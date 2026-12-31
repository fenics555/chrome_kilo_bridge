# Changelog — chrome_kilo_bridge

Формат — Keep a Changelog; версии по SemVer. Дом версии — файл `VERSION`; манифест сборки — `build.json` (генератор `build.py`).

## [2.0.0] — 31.12.2026

### Added
- Версионность моста (ТЗ V1): `VERSION` (2.0.0), `build.py` → `build.json` — sha256 tracked-файлов, детерминированный `ext_build` (concatenation содержимого `extension/*` по имени, 12 hex), git commit/branch/dirty, UTC timestamp; запись атомарная (`tmp` → `os.replace`), идемпотентна (повтор — идентичен, кроме `build`).
- `bridge_core.py`: `bridge_version()` (читает `VERSION`, fallback `unknown`), `build_info()` (читает `build.json`, fallback — расчёт на лету), `check_build_drift()`; при старте/импорте — `BUILD_LOADED` (SYS/ACTION); при расхождении sha файла с `build.json` — WARN `BUILD_DRIFT file=... expected=... actual=...`.
- Команды `version` и `build_info` (HANDLERS); поля `bridge_version`, `ext_version`, `ext_build`, `build`, `git_commit`, `git_dirty` в `cmd_status` и health-объекте; `releaseId` health = `ext_build` (вместо RUN_ID).

### Покрывающие коммиты (S1–S4, по ТЗ)
- e79b410 — mainLoop single-instance + backoff + quota-throttle (background.js); заголовки X-Ext-Build/X-KB-Backoff/ext_version (bridge_http).
- 08992b1 — done-guard: resumeLast не доставляет state==done (race SW-crash после report).
- b2c3742 — клиентский auto-reload по ext_build (`kb_last_reloaded_build` + backoff + pending), живой guard content.js.

## [1.0.x] — до 2.0.0
- Версионности не было (константа `VERSION = "V1"`); коммиты 25a83fc…b035209 — паритет schema, policy-гейт, UTF-8 BOM-фикс, chat_state health, stale-task guard.
