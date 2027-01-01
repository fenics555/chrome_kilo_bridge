# -*- coding: utf-8 -*-
"""Пакет 01.01.2027 (null-семантика chat_state): гейт send (NULL_GATE) — chat_state=None
или UNKNOWN отвергается CHAT_STATE_UNKNOWN, read не блокируется; гонка probe
(PROBE_ORDER) — record_chat_state вызывается до EVENTS.set() и пишет null+ts даже когда
payload.chat_state отсутствует. Mock без сети/Chrome, пути перенаправлены в fixture,
реальный state.json не трогается."""
import json
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bridge_core  # noqa: E402
import ext_transport  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
FIX.mkdir(exist_ok=True)
POLICY = ROOT / "policy.yaml"
TARGET_URL = "https://chat.deepseek.com/chat"
TAB = "93"

CALLS = []
ORDER = []


def _clean():
    ext_transport.SEEN.clear()
    ext_transport.PENDING.clear()
    ext_transport.TASKS.clear()
    ext_transport.TAB_EVENTS.clear()
    ext_transport.EVENTS.clear()
    bridge_core.STATE_PATH = FIX / "test_state_null_gate.json"
    bridge_core.JOURNAL_PATH = FIX / "test_journal_null_gate.jsonl"
    bridge_core.JOURNAL_PATH.write_text("", encoding="utf-8")
    bridge_core.STATE_PATH.write_text("{}", encoding="utf-8")
    cfg = dict(bridge_core.DEFAULT_CONFIG)
    cfg["transport_mode"] = "ext"
    cfg["cdp_port"] = 1
    cfg["dry_run"] = True
    bridge_core.CONFIG_PATH = FIX / "test_config_null_gate.json"
    bridge_core.CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    bridge_core.POLICY_PATH = POLICY
    ext_transport._seen(TAB, "mock", TARGET_URL)
    bridge_core.select_tab(TAB)


def _fake_transport(cmd, **kw):
    CALLS.append(cmd)
    if cmd == "tabs":
        return {"tabs": [{"tab_id": TAB, "url": TARGET_URL}]}
    return {"cmd": cmd, "ok": True}


class _OrderEvent(threading.Event):
    def set(self):
        ORDER.append("set")


def test_null_gate_and_record_before_event_set():
    orig = (bridge_core.STATE_PATH, bridge_core.JOURNAL_PATH,
            bridge_core.CONFIG_PATH, bridge_core.POLICY_PATH)
    orig_record = bridge_core.record_chat_state
    orig_transport = bridge_core._TRANSPORTS.get("ext")
    try:
        _clean()
        bridge_core._TRANSPORTS["ext"] = _fake_transport
        # NULL_GATE: UNKNOWN -> send отвергнут, read не блокируется
        r = bridge_core.run("send", text="проверка null-гейта")
        assert r.get("error") == "CHAT_STATE_UNKNOWN", r
        assert "send" not in CALLS, CALLS
        bridge_core.run("read")
        assert "read" in CALLS, CALLS
        # после записи состояния send-гейт открывается
        bridge_core.record_chat_state(TAB, {"state": "ready", "message_count": 1})
        assert bridge_core.chat_state_gate("send") is None
        # PROBE_ORDER: record_chat_state до EVENTS.set(), null+ts без payload.chat_state
        bridge_core.STATE_PATH.write_text("{}", encoding="utf-8")
        ORDER.clear()

        def rec(tab, chat_state, message_count=None):
            ORDER.append("record")
            return orig_record(tab, chat_state, message_count)

        bridge_core.record_chat_state = rec
        tid = "probe-order"
        ext_transport.TASKS[tid] = {"task_id": tid, "state": "pending", "tab_id": TAB,
                                    "payload": {"cmd": "read"}}
        ext_transport.EVENTS[tid] = _OrderEvent()
        out = ext_transport.submit_result(tid, "ok", {"text": "ответ без chat_state"})
        assert out.get("ok"), out
        assert ORDER == ["record", "set"], ORDER
        st = bridge_core.get_state()
        assert st.get("chat_state") is None, st
        assert st.get("chat_state_ts"), st
    finally:
        bridge_core.record_chat_state = orig_record
        if orig_transport is not None:
            bridge_core._TRANSPORTS["ext"] = orig_transport
        ext_transport.SEEN.clear()
        ext_transport.PENDING.clear()
        ext_transport.TASKS.clear()
        ext_transport.TAB_EVENTS.clear()
        ext_transport.EVENTS.clear()
        (bridge_core.STATE_PATH, bridge_core.JOURNAL_PATH,
         bridge_core.CONFIG_PATH, bridge_core.POLICY_PATH) = orig


if __name__ == "__main__":
    test_null_gate_and_record_before_event_set()
    print("ok", "test_null_gate_and_record_before_event_set")
