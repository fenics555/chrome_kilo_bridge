# -*- coding: utf-8 -*-
"""§10 2.2.0 (телеметрия А): пулт логирует ext_task_received / ext_task_done /
ext_task_errored (state=error) с trace_id на строке; journal-запись ext path — prefix
ext_<idem_key> + trace_id; heartbeat GET /api/heartbeat логирует ext_heartbeat с trace_id.
Mock, без сети/Chrome; логи — в fixture, не в реальный outputs.log. Харнесные строки
сохраняют формат rlog (op + trace_id + idem_key), как B3/A6-тесты."""
import json
import re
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
HEX32_RE = re.compile(r"^[0-9a-f]{32}$")

rows = []


def _mock_log():
    def fn(op, detail="", *a, **kw):
        rows.append({"op": op, "detail": detail, "trace_id": kw.get("trace_id"), "idem_key": kw.get("idem_key")})
    return fn


def _clean(tab, tag):
    rows.clear()
    for store in (ext_transport.SEEN, ext_transport.PENDING, ext_transport.TASKS,
                  ext_transport.EVENTS, ext_transport.TAB_EVENTS):
        store.clear()
    bridge_core.STATE_PATH = FIX / f"test_state_{tag}.json"
    bridge_core.JOURNAL_PATH = FIX / f"test_journal_{tag}.jsonl"
    bridge_core.JOURNAL_PATH.write_text("")
    bridge_core.POLICY_PATH = POLICY
    ext_transport._seen(tab, "mock", TARGET_URL)
    return tab


def test_ext_telemetry_received_done_and_journal_prefix():
    saved = bridge_core.soft_log
    bridge_core.soft_log = _mock_log()
    try:
        tab = _clean("81", "telemetry_ok")
        box = {}
        th = threading.Thread(target=lambda: box.update(ext_transport.enqueue(
            "send", tab, {"text": "телеметрия A", "idem_key": "r5-tel-2200"}, timeout=5)))
        th.start()
        time.sleep(0.1)
        t1 = ext_transport.poll("mock", tab, 1)
        assert t1 and t1.get("task_id"), t1
        recv = [r for r in rows if r["op"] == "ext_task_received"]
        assert recv and HEX32_RE.match(recv[0]["trace_id"] or ""), rows
        assert recv[0]["idem_key"] == "r5-tel-2200", recv
        j = [json.loads(l) for l in bridge_core.JOURNAL_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
        assert j and j[0].get("event") == "ext_r5-tel-2200", j  # journal-запись: prefix ext_<idem_key>
        assert HEX32_RE.match(j[0].get("trace_id") or ""), j     # trace_id был потерян в journal — исправлено
        assert j[0].get("idem_key") == "r5-tel-2200", j
        ext_transport.submit_result(t1["task_id"], "done", None)
        th.join(timeout=6)
        done = [r for r in rows if r["op"] == "ext_task_done"]
        assert done and done[0]["trace_id"] == recv[0]["trace_id"], rows  # один trace на весь путь
        assert all(HEX32_RE.match(r["trace_id"] or "") for r in rows), rows
    finally:
        bridge_core.soft_log = saved


def test_ext_telemetry_error_path():
    saved = bridge_core.soft_log
    bridge_core.soft_log = _mock_log()
    try:
        tab = _clean("82", "telemetry_err")
        box = {}
        th = threading.Thread(target=lambda: box.update(ext_transport.enqueue(
            "read", tab, {"idem_key": "r5-tel-err"}, timeout=5)))
        th.start()
        time.sleep(0.1)
        t1 = ext_transport.poll("mock", tab, 1)
        assert t1 and t1.get("task_id"), t1
        ext_transport.submit_result(t1["task_id"], "error", {"error": "TEST_ERR"})
        th.join(timeout=6)
        err = [r for r in rows if r["op"] == "ext_task_errored"]
        assert err and err[0]["trace_id"], rows
        assert not [r for r in rows if r["op"] == "ext_task_done"], rows
    finally:
        bridge_core.soft_log = saved


def test_heartbeat_get_route():
    src = (ROOT / "bridge_http.py").read_text(encoding="utf-8")
    get_block = src[src.index("def _handle_get"):src.index("def do_POST")]
    assert 'elif path == "/api/heartbeat"' in get_block, get_block
    assert 'soft_log("ext_heartbeat"' in get_block and "trace_id=" in get_block, get_block
    bg = (ROOT / "extension" / "background.js").read_text(encoding="utf-8")
    assert '"/api/heartbeat"' in bg and "async function sendHeartbeat()" in bg, bg
    i = bg.index("async function mainLoop()")
    assert "await sendHeartbeat();" in bg[i:i + 900], bg[i:i + 900]  # окно 900: вариант А — ресинк до sendHeartbeat (факт. дистанция 839)
    assert "await apiPoll(null, pollTab, WAIT, pollUrl);" in bg, bg  # apiPoll/mainLoop не сломаны
    assert "await checkExpectedVersion();" in bg[i:i + 900], bg[i:i + 900]  # Fix 4 сохранён


if __name__ == "__main__":
    for fn in [test_ext_telemetry_received_done_and_journal_prefix, test_ext_telemetry_error_path,
               test_heartbeat_get_route]:
        fn()
        print("ok", fn.__name__)
