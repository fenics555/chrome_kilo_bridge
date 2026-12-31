# -*- coding: utf-8 -*-
r"""Клиент живого пульта для внешних рук (CLI, файловый API).

В режиме transport_mode=ext задачу исполняет только тот процесс, который поллит расширение,
то есть bridge_http на ui_port. Поэтому внешняя рука не может исполнять ext-команды «у себя»:
она обязана отправить их пульту по HTTP. Локальные команды (файлы state/journal/config)
исполняются в процессе — это дешёвые чтения без транспорта.
"""

import json
import urllib.error
import urllib.request

import bridge_core

LOCAL_COMMANDS = {"status", "journal", "report", "config", "policy", "pause", "resume",
                  "health", "schema", "ping"}

ROUTES = {"tab_select": "tabs/select", "tab_open": "tabs/open", "tab_list": "tabs/list",
          "tab_switch": "tabs/switch", "chip_remove": "chip/remove", "launch": "chrome/launch"}


def pult_url(cmd):
    cfg = bridge_core.load_config()
    return "http://127.0.0.1:%d/api/%s" % (int(cfg.get("ui_port") or 11520), ROUTES.get(cmd, cmd))


def call(cmd, timeout=None, **kw):
    if cmd in LOCAL_COMMANDS or bridge_core.load_config().get("transport_mode") != "ext":
        return bridge_core.run(cmd, **kw)
    url = pult_url(cmd)
    body = {str(k): v for k, v in kw.items() if v is not None}
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json; charset=utf-8"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=float(timeout or 30)) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.URLError as exc:
        return {"cmd": cmd, "error": "PULT_UNAVAILABLE", "detail": str(exc)[:160], "pult": url}
    except Exception as exc:  # noqa: BLE001
        return {"cmd": cmd, "error": "PULT_ERROR", "detail": str(exc)[:160], "pult": url}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {"cmd": cmd, "error": "PULT_BAD_JSON", "raw": raw[:160]}
    if isinstance(parsed, dict) and "result" in parsed:
        return parsed["result"]
    return parsed
