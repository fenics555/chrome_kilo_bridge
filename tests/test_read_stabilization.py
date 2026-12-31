# -*- coding: utf-8 -*-
"""C3 (пакет 31.12.2026): read опрашивается до стабилизации — 2 одинаковых sha подряд или
явный стоп-маркер payload['stabilized']; отдельный таймаут на генерацию (READ_TIMEOUT);
без стабилизации — явная ошибка READ_NOT_STABILIZED. Mock без сети/Chrome: poll+submit_result."""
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
    bridge_core.STATE_PATH = FIX / "test_state_read_stabilization.json"
    bridge_core.JOURNAL_PATH = FIX / "test_journal_read_stabilization.jsonl"
    bridge_core.JOURNAL_PATH.write_text("")
    bridge_core.POLICY_PATH = POLICY
    ext_transport._seen(tab, "mock", TARGET_URL)
    return tab


def test_two_identical_shas_stabilize_read():
    tab = _clean("60")
    box = {}
    th = threading.Thread(target=lambda: box.update(ext_transport.read_stabilized(tab, timeout=4, interval=0.2, payload={})))
    th.start()
    time.sleep(0.15)
    t1 = ext_transport.poll("mock", tab, 1)
    assert t1 and t1.get("task_id"), t1
    ext_transport.submit_result(t1["task_id"], "ok", {"text": "ответ A"})
    time.sleep(0.3)
    t2 = ext_transport.poll("mock", tab, 1)
    assert t2 and t2.get("task_id"), t2
    ext_transport.submit_result(t2["task_id"], "ok", {"text": "ответ A"})
    th.join(timeout=6)
    assert box.get("stabilized") is True, box
    assert box.get("answer_sha256") == bridge_core.sha("ответ A"), box
    assert bridge_core.get_state().get("last_answer_sha") == bridge_core.sha("ответ A")


def test_stop_marker_stabilizes_without_second_snapshot():
    tab = _clean("61")
    box = {}
    th = threading.Thread(target=lambda: box.update(ext_transport.read_stabilized(tab, timeout=3, interval=0.2, payload={})))
    th.start()
    time.sleep(0.15)
    t1 = ext_transport.poll("mock", tab, 1)
    assert t1 and t1.get("task_id"), t1
    ext_transport.submit_result(t1["task_id"], "ok", {"text": "ответ B", "stabilized": True})
    th.join(timeout=4)
    assert box.get("stabilized") is True and box.get("answer_sha256") == bridge_core.sha("ответ B"), box
    assert tab not in ext_transport.PENDING, ext_transport.PENDING


def test_no_stabilization_explicit_error_not_last_snapshot():
    tab = _clean("62")
    box = {}
    th = threading.Thread(target=lambda: box.update(ext_transport.read_stabilized(tab, timeout=1.5, interval=0.2, payload={})))
    th.start()
    time.sleep(0.15)
    t1 = ext_transport.poll("mock", tab, 1)
    assert t1 and t1.get("task_id"), t1
    ext_transport.submit_result(t1["task_id"], "ok", {"text": "ответ C"})
    th.join(timeout=6)
    assert box.get("error") == "READ_NOT_STABILIZED", box
    assert box.get("stabilized") is False, box
    assert box.get("code") == 1005, box
    assert box.get("last_seen") == "ответ C", box


if __name__ == "__main__":
    for fn in [test_two_identical_shas_stabilize_read,
               test_stop_marker_stabilizes_without_second_snapshot,
               test_no_stabilization_explicit_error_not_last_snapshot]:
        fn()
        print("ok", fn.__name__)
