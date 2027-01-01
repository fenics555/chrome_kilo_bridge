# -*- coding: utf-8 -*-
"""Пакет 01.01.2027 (chat_state_ts + POST /api/probe): record_chat_state пишет UTC-ISO
время записи chat_state, /api/status выдаёт chat_state_ts (null при отсутствии), POST /api/probe
вызывает существующий read-дизпетч (sync, без файла api\\in, без apply:true) и возвращает
{ok, chat_state, chat_state_ts}. Mock без сети/Chrome: poll+submit_result. Пути перенаправлены
в fixture, реальный state.json не трогается."""
import json
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bridge_core  # noqa: E402
import bridge_http  # noqa: E402
import ext_transport  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
FIX.mkdir(exist_ok=True)
POLICY = ROOT / "policy.yaml"
TARGET_URL = "https://chat.deepseek.com/chat"


def _clean(tab):
    ext_transport.SEEN.clear()
    ext_transport.PENDING.clear()
    ext_transport.TASKS.clear()
    ext_transport.TAB_EVENTS.clear()
    ext_transport.EVENTS.clear()
    bridge_core.STATE_PATH = FIX / "test_state_probe_ts.json"
    bridge_core.JOURNAL_PATH = FIX / "test_journal_probe_ts.jsonl"
    bridge_core.JOURNAL_PATH.write_text("", encoding="utf-8")
    bridge_core.STATE_PATH.write_text("{}", encoding="utf-8")
    cfg = dict(bridge_core.DEFAULT_CONFIG)
    cfg["transport_mode"] = "ext"
    cfg["cdp_port"] = 1
    cfg["dry_run"] = True
    bridge_core.CONFIG_PATH = FIX / "test_config_probe_ts.json"
    bridge_core.CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    bridge_core.POLICY_PATH = POLICY
    ext_transport._seen(tab, "mock", TARGET_URL)
    return tab


def test_probe_records_chat_state_ts_and_route_returns_it():
    orig = (bridge_core.STATE_PATH, bridge_core.JOURNAL_PATH, bridge_core.CONFIG_PATH, bridge_core.POLICY_PATH)
    tab = None
    try:
        tab = _clean("64")
        assert bridge_http.POST_ROUTES.get("probe") == "probe"
        # null при отсутствии записи: probe без вкладки (read-дизпетч сразу NO TAB SELECTED)
        out0 = bridge_http.probe_read({})
        assert out0.get("ok") is False and out0.get("chat_state") is None, out0
        assert out0.get("chat_state_ts") is None, out0
        # sync read-путь: читатель ждёт результат, submit_result обновляет chat_state_ts
        box = {}
        th = threading.Thread(target=lambda: box.update(bridge_http.probe_read({"tab_id": tab})))
        th.start()
        time.sleep(0.15)
        t1 = ext_transport.poll("mock", tab, 1)
        assert t1 and t1.get("task_id"), t1
        ext_transport.submit_result(t1["task_id"], "ok", {"text": "ответ probe", "stabilized": True,
                                                          "chat_state": {"state": "ready", "message_count": 2}})
        th.join(timeout=6)
        assert box.get("ok") is True, box
        assert box.get("chat_state") == "ready", box
        ts = box.get("chat_state_ts")
        assert ts and datetime.fromisoformat(ts).tzinfo is not None and ts.endswith("+00:00"), ts
        assert box.get("task_id") == t1["task_id"], box
        assert bridge_core.get_state().get("chat_state_ts") == ts
        assert bridge_core.run("status").get("chat_state_ts") == ts
        assert not (FIX / "api_in").exists()
    finally:
        ext_transport.SEEN.clear()
        ext_transport.PENDING.clear()
        ext_transport.TASKS.clear()
        ext_transport.TAB_EVENTS.clear()
        ext_transport.EVENTS.clear()
        (bridge_core.STATE_PATH, bridge_core.JOURNAL_PATH,
         bridge_core.CONFIG_PATH, bridge_core.POLICY_PATH) = orig


if __name__ == "__main__":
    test_probe_records_chat_state_ts_and_route_returns_it()
    print("ok", "test_probe_records_chat_state_ts_and_route_returns_it")
