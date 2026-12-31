# -*- coding: utf-8 -*-
"""C1 (пакет 31.12.2026): отдельный lease/deadline для read (долгая генерация >28 с) —
READ_LEASE_TTL/READ_TIMEOUT, продление по poll/heartbeat; EXT_DEADLINE=28 для коротких
задач не трогать. Изолированно, без сети/Chrome: ext_transport с чистыми реестрами."""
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


def _clean(tab):
    ext_transport.SEEN.clear()
    ext_transport.PENDING.clear()
    ext_transport.TASKS.clear()
    ext_transport.TAB_EVENTS.clear()
    ext_transport.EVENTS.clear()
    bridge_core.STATE_PATH = FIX / "test_state_read_lease.json"
    bridge_core.JOURNAL_PATH = FIX / "test_journal_read_lease.jsonl"
    bridge_core.JOURNAL_PATH.write_text("")
    bridge_core.POLICY_PATH = POLICY
    ext_transport._seen(tab, "mock", TARGET_URL)
    return tab


def test_read_lease_constants_separate_short_tasks_untouched():
    assert ext_transport.READ_LEASE_TTL > 28.0, ext_transport.READ_LEASE_TTL
    assert ext_transport.READ_TIMEOUT > 28.0, ext_transport.READ_TIMEOUT
    # короткие задачи не тронуты
    assert ext_transport.EXT_DEADLINE == 28.0 and ext_transport.LEASE_TTL == 32.0


def test_read_task_gets_read_lease():
    tab = _clean("53")
    box = {}
    th = threading.Thread(target=lambda: box.update(ext_transport.enqueue("read", tab, {}, timeout=3)))
    th.start()
    time.sleep(0.1)
    task = ext_transport.poll("mock", tab, 1)
    assert task and task.get("task_id"), task
    assert (task.get("payload") or {}).get("cmd") == "read", task
    assert task["lease_deadline"] > time.monotonic() + 30.0, task["lease_deadline"]
    ext_transport.submit_result(task["task_id"], "ok", {"text": "ответ"})
    th.join(timeout=5)
    assert box.get("error") is None, box


def test_heartbeat_poll_extends_read_deadline():
    tab = _clean("54")
    box = {}
    th = threading.Thread(target=lambda: box.update(ext_transport.enqueue("read", tab, {}, timeout=4)))
    th.start()
    time.sleep(0.1)
    task = ext_transport.poll("mock", tab, 1)
    assert task and task.get("task_id"), task
    before = task["lease_deadline"]
    r = ext_transport.poll("mock", tab, 1)
    assert r.get("error") == "STALE_TASK", r  # A4: не повторная доставка
    assert task["lease_deadline"] > before, f"heartbeat не продлил: {before} -> {task['lease_deadline']}"
    ext_transport.submit_result(task["task_id"], "ok", {"text": "ответ"})
    th.join(timeout=6)
    assert box.get("error") is None, box


def test_short_send_task_keeps_short_lease():
    tab = _clean("55")
    box = {}
    th = threading.Thread(target=lambda: box.update(ext_transport.enqueue("send", tab, {"text": "короткая"}, timeout=3)))
    th.start()
    time.sleep(0.1)
    task = ext_transport.poll("mock", tab, 1)
    assert task and task.get("task_id"), task
    assert time.monotonic() + 34.0 > task["lease_deadline"] > time.monotonic() + 28.0, task["lease_deadline"]
    ext_transport.submit_result(task["task_id"], "ok", None)
    th.join(timeout=5)


if __name__ == "__main__":
    for fn in [test_read_lease_constants_separate_short_tasks_untouched,
               test_read_task_gets_read_lease,
               test_heartbeat_poll_extends_read_deadline,
               test_short_send_task_keeps_short_lease]:
        fn()
        print("ok", fn.__name__)
