# -*- coding: utf-8 -*-
"""T1 (тестовый долг, 31.12.2026): сценарии tests/mock_ext.py (#3 duplicate, #4 stale-цепочка)
оформляемые pytest-случаи: mock ext, без сети/Chrome, порт не открывается.
НЕ дублирует test_stale_task_poll.py (там уже: inflight-без-resume -> STALE_TASK, poll
resume -> stale+execute:false, маппинг 409). Здесь недостающее: duplicate-result guard,
stale-цепочка до result/guard-ответов, SEEN-регистрация первым poll, dual-poll race,
долг D2A6B3 (PENDING-prune) — закрыт фиксом 31.12.2026: тест отражает поведение после фикса.
"""
import json
import sys
import threading
import time
from pathlib import Path

import pytest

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


def _clean(tab, logname, seen=True):
    ext_transport.SEEN.clear()
    ext_transport.PENDING.clear()
    ext_transport.TASKS.clear()
    ext_transport.TAB_EVENTS.clear()
    ext_transport.EVENTS.clear()
    saved_paths = (bridge_core.STATE_PATH, bridge_core.JOURNAL_PATH, bridge_core.POLICY_PATH)
    bridge_core.STATE_PATH = FIX / f"test_state_scen_{tab}.json"
    bridge_core.JOURNAL_PATH = FIX / "test_journal_scenarios.jsonl"
    bridge_core.JOURNAL_PATH.write_text("")
    bridge_core.POLICY_PATH = POLICY
    saved = bridge_core.soft_log
    _log_to_fixture(logname)
    if seen:
        ext_transport._seen(tab, "mock", TARGET_URL)
    return tab, saved, saved_paths


def test_first_poll_registers_seen_and_returns_none():
    # mock_ext.py:121 (#4): poll до enqueue -> None; вкладка попадает в SEEN.
    tab, saved, paths = _clean("80", "test_log_scen_80.jsonl", seen=False)
    try:
        assert ext_transport.poll("mock", tab, 1) is None
        assert tab in ext_transport.SEEN, f"SEEN не зарегистрирован первым poll: {dict(ext_transport.SEEN)}"
    finally:
        bridge_core.soft_log = saved
        bridge_core.STATE_PATH, bridge_core.JOURNAL_PATH, bridge_core.POLICY_PATH = paths


def test_second_result_report_flag_duplicate():
    # mock_ext.py:116-118 (#3): duplicate-delivery guard — второй result -> duplicate=True.
    tab, saved, paths = _clean("81", "test_log_scen_81.jsonl")
    try:
        box = {}
        th = threading.Thread(target=lambda: box.update(
            ext_transport.enqueue("send", tab, {"text": "задача dup-A"}, timeout=4)))
        th.start()
        time.sleep(0.1)
        t = ext_transport.poll("mock", tab, 1)
        assert t and t.get("task_id"), t
        r1 = ext_transport.submit_result(t["task_id"], "ok", None)
        assert r1.get("ok") and not r1.get("duplicate"), r1
        r2 = ext_transport.submit_result(t["task_id"], "ok", None)
        assert r2.get("ok") and r2.get("duplicate") is True, r2
        th.join(timeout=6)
    finally:
        bridge_core.soft_log = saved
        bridge_core.STATE_PATH, bridge_core.JOURNAL_PATH, bridge_core.POLICY_PATH = paths


def test_stale_chain_result_and_reenqueue_hit_guards():
    # mock_ext.py:120-130 (#4): F5-resume -> stale; result на stale -> STALE_TASK;
    # повтор send тем же текстом -> DUPLICATE_SEND (дедуп до записи, bridge_core.py:565 читает ext_tab_id).
    tab, saved, paths = _clean("82", "test_log_scen_82.jsonl")
    try:
        box = {}
        th = threading.Thread(target=lambda: box.update(
            ext_transport.enqueue("send", tab, {"text": "до F5"}, timeout=3)))
        th.start()
        time.sleep(0.1)
        t = ext_transport.poll("mock", tab, 1)
        assert t and t.get("task_id"), t
        r = ext_transport.poll("mock", tab, 1, op="resume")
        assert r.get("state") == "stale_after_reload", r
        r4 = ext_transport.submit_result(t["task_id"], "ok", None)
        assert r4.get("error") == "STALE_TASK", r4
        th.join(timeout=7)
        r5 = ext_transport.enqueue("send", tab, {"text": "до F5"}, timeout=1)
        assert r5.get("error") == "DUPLICATE_SEND", r5
    finally:
        bridge_core.soft_log = saved
        bridge_core.STATE_PATH, bridge_core.JOURNAL_PATH, bridge_core.POLICY_PATH = paths


def test_dual_poll_race_exactly_one_delivery():
    # Недостающее (dual-poll race на mock): два конкурентных poll на одну pending ->
    # ровно одна доставка, вторая -> STALE_TASK (guard A4, ext_transport.py:247).
    tab, saved, paths = _clean("83", "test_log_scen_83.jsonl")
    try:
        box = {}
        th = threading.Thread(target=lambda: box.update(
            ext_transport.enqueue("send", tab, {"text": "гонка A4"}, timeout=4)))
        th.start()
        time.sleep(0.1)
        outs = {}
        threads = [threading.Thread(target=lambda i=i: outs.update({i: ext_transport.poll("mock", tab, 1)}))
                   for i in (1, 2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=6)
        delivered = [r for r in outs.values() if r and r.get("task_id") and "state" in r]
        errors = [r for r in outs.values() if r and r.get("error")]
        assert len(delivered) == 1 and len(errors) == 1, f"{outs}"
        assert errors[0]["error"] == "STALE_TASK", outs
        ext_transport.submit_result(delivered[0]["task_id"], "ok", None)
        th.join(timeout=6)
    finally:
        bridge_core.soft_log = saved
        bridge_core.STATE_PATH, bridge_core.JOURNAL_PATH, bridge_core.POLICY_PATH = paths


def test_pending_prune_clears_pending_after_fix():
    # ДОЛГ D2A6B3 ЗАКРЫТ фиксом (31.12.2026): stale_on_resume по-прежнему оставляет PENDING на
    # stale-задачу (зоны не тронуты), но TTL-prune A6 теперь снимает и PENDING[tab]
    # (ext_transport.py:119-131) -> poll/enqueue не читают TASKS[pruned_tid].
    # Поведение после фикса: poll -> 204 (None), без KeyError. Остаток долга:
    # путь таймаута enqueue по-прежнему индексирует TASKS[task_id] без .get (:197) ->
    # KeyError, если задачу прибили prune'ом во время ev.wait. Тест отражает ФАКТ, не маскирует.
    tab, saved, paths = _clean("84", "test_log_scen_84.jsonl")
    try:
        box = {}
        def worker():
            try:
                box.update(ext_transport.enqueue("send", tab, {"text": "долг A6"}, timeout=2))
            except KeyError:  # остаток долга: TASKS[task_id] без .get (:197, путь таймаута)
                box["keyerror"] = True
        th = threading.Thread(target=worker)
        th.start()
        time.sleep(0.1)
        t = ext_transport.poll("mock", tab, 1)
        assert t and t.get("state") == "inflight", t
        stale = ext_transport.stale_on_resume(tab)
        assert stale and stale.get("state") == "stale_after_reload", stale
        tid = ext_transport.PENDING.get(tab)
        assert tid == t["task_id"], f"stale_on_resume должен был оставить PENDING (зона долга): {tid}"
        ext_transport.prune_tasks(0)
        assert ext_transport.TASKS.get(tid) is None, "prune должен был удалить терминальную stale-задачу"
        assert ext_transport.PENDING.get(tab) is None, "фикс: prune снимает PENDING вместе с TASKS"
        assert ext_transport.poll("mock", tab, 1) is None, "фикс: poll после prune -> 204, без KeyError"
        th.join(timeout=7)
        assert box.get("keyerror") is True, f"остаток долга на пути таймаута enqueue (:197): {box}"
    finally:
        bridge_core.soft_log = saved
        bridge_core.STATE_PATH, bridge_core.JOURNAL_PATH, bridge_core.POLICY_PATH = paths


if __name__ == "__main__":
    for fn in [test_first_poll_registers_seen_and_returns_none,
               test_second_result_report_flag_duplicate,
               test_stale_chain_result_and_reenqueue_hit_guards,
               test_dual_poll_race_exactly_one_delivery,
               test_pending_prune_clears_pending_after_fix]:
        fn()
        print("ok", fn.__name__)
