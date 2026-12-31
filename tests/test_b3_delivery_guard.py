# -*- coding: utf-8 -*-
"""B3 (пакет 31.12.2026): повторная сверка SEEN[tab].url с target_domain в МОМЕНТ доставки
(poll/resume), не только при enqueue. Mock, без сети/Chrome; логи — в fixture, не в реальный outputs.log."""
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge_core  # noqa: E402
import ext_transport  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
FIX.mkdir(exist_ok=True)
POLICY = ROOT / "policy.yaml"
TARGET_URL = "https://chat.deepseek.com/chat"


def _log_to_fixture(name):
    logf = FIX / name
    logf.write_text("")
    saved = bridge_core.soft_log
    def fn(op, detail="", *a, **kw):
        with logf.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"op": op, "detail": detail}, ensure_ascii=False) + "\n")
    bridge_core.soft_log = fn
    return saved


def _clean(tab):
    ext_transport.SEEN.clear()
    ext_transport.PENDING.clear()
    ext_transport.TASKS.clear()
    ext_transport.EVENTS.clear()
    ext_transport.TAB_EVENTS.clear()
    bridge_core.STATE_PATH = FIX / "test_state_b3_delivery.json"
    bridge_core.JOURNAL_PATH = FIX / "test_journal_b3_delivery.jsonl"
    bridge_core.JOURNAL_PATH.write_text("")
    bridge_core.POLICY_PATH = POLICY
    ext_transport._seen(tab, "mock", TARGET_URL)
    return tab


def test_delivery_after_url_change_returns_wrong_target_tab():
    tab = _clean("70")
    saved_log = _log_to_fixture("test_log_b3_delivery.jsonl")
    try:
        box = {}
        th = threading.Thread(target=lambda: box.update(
            ext_transport.enqueue("send", tab, {"text": "задача B3"}, timeout=5)))
        th.start()
        time.sleep(0.1)
        t1 = ext_transport.poll("mock", tab, 1)
        assert t1 and t1.get("task_id"), t1  # доставка при целевом URL — ок
        # URL вкладки изменился после enqueue: в момент следующей доставки — отказ
        ext_transport.SEEN[tab]["url"] = "https://evil.example.com/chat"
        r = ext_transport.poll("mock", tab, 1)
        assert r.get("error") == "WRONG_TARGET_TAB", r
        assert r.get("actual_url") == "https://evil.example.com/chat", r
        ext_transport.submit_result(t1["task_id"], "ok", None)
        th.join(timeout=6)
    finally:
        bridge_core.soft_log = saved_log


def test_delivery_with_empty_url_returns_target_unverified():
    tab = _clean("71")
    saved_log = _log_to_fixture("test_log_b3_empty_url.jsonl")
    try:
        box = {}
        th = threading.Thread(target=lambda: box.update(
            ext_transport.enqueue("send", tab, {"text": "задача B3b"}, timeout=5)))
        th.start()
        time.sleep(0.1)
        t1 = ext_transport.poll("mock", tab, 1)
        assert t1 and t1.get("task_id"), t1
        ext_transport.SEEN[tab]["url"] = ""
        r = ext_transport.poll("mock", tab, 1)
        assert r.get("error") == "TARGET_UNVERIFIED", r
        assert "state" not in r, f"задача доставлена при пустом URL: {r}"
        ext_transport.submit_result(t1["task_id"], "ok", None)
        th.join(timeout=6)
    finally:
        bridge_core.soft_log = saved_log


if __name__ == "__main__":
    for fn in [test_delivery_after_url_change_returns_wrong_target_tab,
               test_delivery_with_empty_url_returns_target_unverified]:
        fn()
        print("ok", fn.__name__)
