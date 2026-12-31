# -*- coding: utf-8 -*-
"""chat_state как элемент checks IETF health-объекта (Эталон V3 §4): {status, checks:[...]} —
checks массив объектов {componentId, componentType, observedValue, status, ...}.
Селекторы — существующие read_selectors (selectors.json) + эвристики chat_state_rules.
health доступен из cmd_status и cmd_health, состояние берётся из записей ext-poll (record_chat_state)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge_core  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
FIX.mkdir(exist_ok=True)
bridge_core.STATE_PATH = FIX / "test_state_health.json"


def _clean_state():
    bridge_core.save_state(dict(bridge_core.DEFAULT_STATE))


def test_health_shape_is_ietf_checks_array():
    _clean_state()
    h = bridge_core.cmd_health()
    assert h.get("cmd") == "health"
    assert h.get("status") in ("pass", "warn", "fail"), h
    checks = h.get("checks")
    assert isinstance(checks, list) and checks, checks
    for c in checks:
        assert isinstance(c, dict), c
        assert {"componentId", "componentType", "status"} <= set(c), c
    chat = [c for c in checks if c["componentId"] == "chat:state"]
    assert chat, checks


def test_chat_state_statuses_mapping_and_counter():
    _clean_state()
    bridge_core.record_chat_state("t1", "ready", 7)
    h = bridge_core.cmd_health()
    chat = [c for c in h["checks"] if c["componentId"] == "chat:state"][0]
    assert chat["status"] == "pass", chat
    cnt = [c for c in h["checks"] if c["componentId"] == "chat:messages"][0]
    assert cnt["observedValue"] == 7, cnt
    assert h["status"] == "pass", h

    bridge_core.record_chat_state("t1", "network_error", 0)
    h2 = bridge_core.cmd_health()
    chat2 = [c for c in h2["checks"] if c["componentId"] == "chat:state"][0]
    assert chat2["status"] == "fail", chat2
    assert h2["status"] == "fail", h2

    bridge_core.record_chat_state("t1", "quota_exceeded", 3)
    h3 = bridge_core.cmd_health()
    chat3 = [c for c in h3["checks"] if c["componentId"] == "chat:state"][0]
    assert chat3["status"] == "warn", chat3
    assert h3["status"] == "warn", h3


def test_health_lands_in_cmd_status():
    _clean_state()
    bridge_core.record_chat_state("t1", "generating", 2)
    s = bridge_core.cmd_status()
    assert s.get("health", {}).get("status") == "warn", s.get("health")
    assert any(c["componentId"] == "chat:state" for c in s["health"]["checks"])


def test_ext_result_records_chat_state():
    _clean_state()
    import ext_transport
    ext_transport.TASKS.clear()
    tid = "tid-health-test"
    ext_transport.TASKS[tid] = {"task_id": tid, "state": "pending", "tab_id": "t9",
                                "payload": {"cmd": "read"}}
    res = ext_transport.submit_result(tid, "ok", {"text": "x", "chat_state": {"state": "ready", "message_count": 4}})
    assert res.get("ok"), res
    st = bridge_core.get_state()
    assert st.get("chat_state") == "ready", st
    assert st.get("chat_message_count") == 4, st


if __name__ == "__main__":
    for fn in [test_health_shape_is_ietf_checks_array, test_chat_state_statuses_mapping_and_counter,
               test_health_lands_in_cmd_status, test_ext_result_records_chat_state]:
        fn()
        print("ok", fn.__name__)
