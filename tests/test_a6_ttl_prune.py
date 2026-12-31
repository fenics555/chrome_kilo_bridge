# -*- coding: utf-8 -*-
"""A6 (пакет 31.12.2026): TTL-очистка TASKS/EVENTS (раньше чистились только SEEN/TAB_EVENTS/PENDING);
SEEN/PENDING/TASKS/EVENTS — под одним _LOCK. Закрыты TOCTOU-зоны ревьювера: дедup вне _LOCK
(зона recent_sent_sha, bridge_core.py:453-564) перенесён под _LOCK в enqueue; stale_on_resume
без _LOCK перенесён под _LOCK. Mock, без сети/Chrome; логи — в fixture, не в реальный outputs.log."""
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
    bridge_core.STATE_PATH = FIX / "test_state_a6_ttl.json"
    bridge_core.JOURNAL_PATH = FIX / "test_journal_a6_ttl.jsonl"
    bridge_core.JOURNAL_PATH.write_text("")
    bridge_core.POLICY_PATH = POLICY
    ext_transport._seen(tab, "mock", TARGET_URL)
    return tab


def test_1000_polls_do_not_grow_tasks_and_events():
    tab = _clean("83")
    saved_log = _log_to_fixture("test_log_a6_ttl.jsonl")
    try:
        for _ in range(1000):
            ev = threading.Event()
            ev.set()  # wake immediate — без реальных long-poll пауз
            ext_transport.TAB_EVENTS[tab] = ev
            ext_transport.poll("mock", tab, 1)
        assert len(ext_transport.TASKS) == 0, len(ext_transport.TASKS)
        assert len(ext_transport.EVENTS) == 0, len(ext_transport.EVENTS)
    finally:
        bridge_core.soft_log = saved_log


def test_ttl_prunes_old_terminal_tasks_and_events():
    tab = _clean("84")
    saved_log = _log_to_fixture("test_log_a6_ttl.jsonl")
    try:
        now = time.time()
        for i in range(1000):
            tid = f"old-task-{i}"
            ext_transport.TASKS[tid] = {"task_id": tid, "state": "done", "tab_id": tab,
                                        "created_ts": now - ext_transport.TASKS_TTL - 1, "payload": {}}
            ext_transport.EVENTS[tid] = threading.Event()
        fresh = "fresh-done-task"
        ext_transport.TASKS[fresh] = {"task_id": fresh, "state": "done", "tab_id": tab,
                                      "created_ts": now, "payload": {}}
        ext_transport.EVENTS[fresh] = threading.Event()
        ext_transport.poll("mock", tab, 1)
        assert len(ext_transport.TASKS) == 1 and fresh in ext_transport.TASKS, ext_transport.TASKS
        assert len(ext_transport.EVENTS) == 1, ext_transport.EVENTS
    finally:
        bridge_core.soft_log = saved_log


def test_dedup_and_stale_on_resume_run_under_shared_lock():
    """TOCTOU-зоны ревьювера: дедup в enqueue и stale_on_resume — только под общим _LOCK."""
    src = (ROOT / "ext_transport.py").read_text(encoding="utf-8")
    enq = src[src.index("def enqueue"):src.index("def check_ext_version")]
    assert "with _LOCK:" in enq, "дедup-зона enqueue без _LOCK"
    assert enq.index("with _LOCK:") < enq.index("recent_sent_sha"), "дедup вне _LOCK"
    stale = src[src.index("def stale_on_resume"):]
    assert "with _LOCK:" in stale, "stale_on_resume без _LOCK"
    assert "with _LOCK:" in src[src.index("def _seen"):src.index("def _require_target_domain")], "_seen без _LOCK"


def test_stale_on_resume_functional_under_lock():
    tab = _clean("85")
    saved_log = _log_to_fixture("test_log_a6_stale.jsonl")
    try:
        tid = "task-85"
        ext_transport.TASKS[tid] = {"task_id": tid, "state": "inflight", "tab_id": tab,
                                    "created_ts": time.time(), "payload": {"cmd": "send"}}
        ext_transport.PENDING[tab] = tid
        task = ext_transport.stale_on_resume(tab)
        assert task and task.get("state") == "stale_after_reload", task
    finally:
        bridge_core.soft_log = saved_log


if __name__ == "__main__":
    for fn in [test_1000_polls_do_not_grow_tasks_and_events,
               test_ttl_prunes_old_terminal_tasks_and_events,
               test_dedup_and_stale_on_resume_run_under_shared_lock,
               test_stale_on_resume_functional_under_lock]:
        fn()
        print("ok", fn.__name__)
