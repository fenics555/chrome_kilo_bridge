# -*- coding: utf-8 -*-
"""A4 (пакет 31.12.2026): повторный poll на inflight без op=resume -> STALE_TASK (409 на пульте),
повторная доставка задачи запрещена; op=resume -> stale_after_reload + execute:false.
Изолированно, без сети/Chrome: только ext_transport с чистыми реестрами."""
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
    bridge_core.STATE_PATH = FIX / "test_state_stale_poll.json"
    bridge_core.JOURNAL_PATH = FIX / "test_journal_stale_poll.jsonl"
    bridge_core.JOURNAL_PATH.write_text("")
    bridge_core.POLICY_PATH = POLICY
    ext_transport._seen(tab, "mock", TARGET_URL)
    return tab


def test_inflight_poll_without_resume_returns_stale_task():
    tab = _clean("51")
    box = {}
    th = threading.Thread(target=lambda: box.update(ext_transport.enqueue("send", tab, {"text": "задача A"}, timeout=3)))
    th.start()
    time.sleep(0.1)
    task = ext_transport.poll("mock", tab, 1)
    assert task and task.get("task_id"), task
    assert task.get("state") == "inflight", task
    r2 = ext_transport.poll("mock", tab, 1)
    assert r2.get("error") == "STALE_TASK", r2
    assert "state" not in r2, f"повторная доставка задачи: {r2}"
    ext_transport.submit_result(task["task_id"], "ok", None)
    th.join(timeout=5)


def test_poll_resume_on_inflight_gives_stale_with_execute_false():
    tab = _clean("52")
    box = {}
    th = threading.Thread(target=lambda: box.update(ext_transport.enqueue("send", tab, {"text": "задача B"}, timeout=3)))
    th.start()
    time.sleep(0.1)
    task = ext_transport.poll("mock", tab, 1)
    assert task and task.get("task_id"), task
    r3 = ext_transport.poll("mock", tab, 1, op="resume")
    assert r3.get("state") == "stale_after_reload", r3
    assert r3.get("execute") is False, r3
    ext_transport.submit_result(task["task_id"], "ok", None)
    th.join(timeout=5)


def test_http_poll_maps_stale_task_to_409():
    src = (ROOT / "bridge_http.py").read_text(encoding="utf-8")
    assert '409 if task["error"] == "STALE_TASK"' in src
    assert '"/api/ext/poll"' in src


if __name__ == "__main__":
    for fn in [test_inflight_poll_without_resume_returns_stale_task,
               test_poll_resume_on_inflight_gives_stale_with_execute_false,
               test_http_poll_maps_stale_task_to_409]:
        fn()
        print("ok", fn.__name__)
