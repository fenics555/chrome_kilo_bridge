# -*- coding: utf-8 -*-
"""§10 2.2.0 (телеметрия А, контракт раунда 3): события ext_task_received/done/errored/heartbeat
с полями trace_id, idem_key, tab_id, client_id, cmd, status, err_kind, duration_ms,
answer_sha256, post_factum, ts; корреляция trace_id между строками outputs.log (rlog —
мок-прокси) и journal; run() генерит trace в kw и несёт в payload; JS-контуры
(report() +trace_id/duration_ms, execTask tel(), heartbeat-будилка). Mock, без сети/Chrome;
логи — в fixture, не в реальный outputs.log."""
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
        rows.append({"op": op, "detail": detail, "trace_id": kw.get("trace_id"),
                     "idem_key": kw.get("idem_key"), "ts": bridge_core.utcnow()})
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
    ext_transport._seen(tab, "contract-mock", TARGET_URL)
    return tab


def test_contract_fields_and_trace_correlation():
    saved = bridge_core.soft_log
    bridge_core.soft_log = _mock_log()
    try:
        tab = _clean("91", "contract_ok")
        box = {}
        th = threading.Thread(target=lambda: box.update(ext_transport.enqueue(
            "send", tab, {"text": "контракт A", "idem_key": "r5-tel-2201"}, timeout=5)))
        th.start()
        time.sleep(0.1)
        t1 = ext_transport.poll("contract-mock", tab, 1)
        assert t1 and t1.get("task_id"), t1
        assert (t1.get("payload") or {}).get("trace_id"), t1  # расширение получает trace в payload
        recv = [r for r in rows if r["op"] == "ext_task_received"]
        assert recv, rows
        d = recv[0]["detail"]
        for token in ("tab=" + tab, "cmd=send", "client=contract-mock", "post_factum=true"):
            assert token in d, d
        j = [json.loads(l) for l in bridge_core.JOURNAL_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
        assert j and j[0].get("event") == "ext_r5-tel-2201", j
        assert recv[0]["trace_id"] == j[0].get("trace_id"), (rows, j)  # outputs.log ↔ journal
        assert recv[0]["idem_key"] == "r5-tel-2201", recv
        ext_transport.submit_result(t1["task_id"], "done", {"text": "ответ A"})
        th.join(timeout=6)
        done = [r for r in rows if r["op"] == "ext_task_done"]
        assert done, rows
        dd = done[0]["detail"]
        for token in ("status=done", "err_kind=OK", "client=contract-mock",
                      "duration_ms=", "answer_sha256=", "post_factum=true"):
            assert token in dd, dd
        assert done[0]["trace_id"] == recv[0]["trace_id"] == j[0].get("trace_id"), rows
        assert all(r.get("ts") for r in rows), rows
    finally:
        bridge_core.soft_log = saved


def test_contract_error_fields():
    saved = bridge_core.soft_log
    bridge_core.soft_log = _mock_log()
    try:
        tab = _clean("92", "contract_err")
        box = {}
        th = threading.Thread(target=lambda: box.update(ext_transport.enqueue(
            "read", tab, {"idem_key": "r5-tel-2202"}, timeout=5)))
        th.start()
        time.sleep(0.1)
        t1 = ext_transport.poll("contract-mock", tab, 1)
        assert t1 and t1.get("task_id"), t1
        ext_transport.submit_result(t1["task_id"], "error", {"error": "TEST_ERR"})
        th.join(timeout=6)
        err = [r for r in rows if r["op"] == "ext_task_errored"]
        assert err, rows
        for token in ("state=error", "err_kind=RUNTIME", "client=contract-mock",
                      "duration_ms=", "answer_sha256=", "post_factum=true"):
            assert token in err[0]["detail"], err[0]["detail"]
        j = [json.loads(l) for l in bridge_core.JOURNAL_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
        assert err[0]["trace_id"] == j[0].get("trace_id"), (rows, j)
    finally:
        bridge_core.soft_log = saved


def test_run_injects_trace_into_ext_payload():
    saved = bridge_core.soft_log
    bridge_core.soft_log = _mock_log()
    try:
        tab = _clean("93", "contract_run")
        tid = bridge_core.gen_trace_id("chip_remove")
        th = threading.Thread(target=lambda: ext_transport.ext_transport(
            "chip_remove", tab=tab, name="x", timeout=1, trace_id=tid))
        th.start()
        time.sleep(0.1)
        t1 = ext_transport.poll("contract-mock", tab, 1)
        assert t1 and t1.get("task_id"), t1
        assert (t1.get("payload") or {}).get("trace_id") == tid, t1
        recv = [r for r in rows if r["op"] == "ext_task_received"]
        assert recv and recv[0]["trace_id"] == tid, rows
        th.join(timeout=3)  # без join: timeout-ветка enqueue падает после _clean() следующего теста
    finally:
        bridge_core.soft_log = saved


def test_js_wiring_patterns():
    bg = (ROOT / "extension" / "background.js").read_text(encoding="utf-8")
    ct = (ROOT / "extension" / "content.js").read_text(encoding="utf-8")
    assert "trace_id: payload && payload.trace_id" in bg and "duration_ms: payload && payload.duration_ms" in bg
    assert 'msg.op === "heartbeat"' in bg
    assert "const t0 = Date.now()" in ct and "const tel = () =>" in ct
    assert 'op: "heartbeat"' in ct and "...tel()" in ct
    src = (ROOT / "bridge_http.py").read_text(encoding="utf-8")
    assert "q.get('trace_id')" in src  # ext_heartbeat по входящему trace_id


def test_resync_and_beattab_patterns():
    bg = (ROOT / "extension" / "background.js").read_text(encoding="utf-8")
    assert "kb_expected_version resync" in bg  # вариант А: exp догоняет manifestVer() после ручного ↻
    assert "beatTab = String(pollTab" in bg    # heartbeat из mainLoop с tab
    i_check = bg.index("await checkExpectedVersion();")
    i_resync = bg.index("kb_expected_version resync")
    i_poll = bg.index("const resp = await apiPoll(null, pollTab")
    assert i_check < i_resync < i_poll, (i_check, i_resync, i_poll)  # ресинк ПОСЛЕ check, до apiPoll


if __name__ == "__main__":
    for fn in [test_contract_fields_and_trace_correlation, test_contract_error_fields,
               test_run_injects_trace_into_ext_payload, test_js_wiring_patterns,
               test_resync_and_beattab_patterns]:
        fn()
        print("ok", fn.__name__)
