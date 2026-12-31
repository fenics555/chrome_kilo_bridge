# -*- coding: utf-8 -*-
"""A4C (долг эстафеты, пакет 31.12.2026): (а) record_answer_sha и verify_answer — ОДНА нормализация
(canonical text: конверт снимается, raw и envelope дают один sha); (б) cmd_send_attach_wait вызывает
record_answer_sha на проверенном ответе. Mock без сети/Chrome; логи — в fixture, не в реальный outputs.log."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge_core  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
FIX.mkdir(exist_ok=True)
SENT = "новое сообщение"
RAW_ANSWER = "ответ ассистента"
ENVELOPE_TEXT = bridge_core.advisor_envelope(RAW_ANSWER, source="ext:9")["text"]


def _log_to_fixture(name):
    logf = FIX / name
    logf.write_text("")
    saved = bridge_core.soft_log
    def fn(op, detail="", *a, **kw):
        with logf.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"op": op, "detail": detail}, ensure_ascii=False) + "\n")
    bridge_core.soft_log = fn
    return saved


def _clean_state():
    bridge_core.STATE_PATH = FIX / "test_state_a4c_canonical.json"
    bridge_core.JOURNAL_PATH = FIX / "test_journal_a4c_canonical.jsonl"
    bridge_core.JOURNAL_PATH.write_text("")
    bridge_core.save_state({"paused": False, "pause_reason": "", "last_answer_sha": ""})


def _mock_run(answer_text):
    def fake(cmd, **kw):
        if cmd == "attach_file":
            return {"cmd": cmd, "state": "done", "result": {}}
        if cmd == "send":
            return {"cmd": cmd, "ok": True}
        if cmd == "read":
            return {"cmd": cmd, "result": {"status": "ok", "payload": {"text": answer_text}}}
        return {"error": "MOCK_NO_CMD", "cmd": cmd}
    return fake


def test_canonical_text_single_normalization():
    assert bridge_core.canonical_text(ENVELOPE_TEXT) == RAW_ANSWER, bridge_core.canonical_text(ENVELOPE_TEXT)
    assert bridge_core.canonical_text(RAW_ANSWER) == RAW_ANSWER


def test_record_answer_sha_and_verify_answer_use_same_normalization():
    _clean_state()
    saved_log = _log_to_fixture("test_log_a4c_canonical.jsonl")
    try:
        h = bridge_core.record_answer_sha(RAW_ANSWER)
        # envelope того же ответа -> тот же canonical sha
        assert bridge_core.sha(bridge_core.canonical_text(ENVELOPE_TEXT)) == h
        sent_sha = bridge_core.sha(SENT)
        # тот же ответ (в конверте) не засчитывается как новый
        assert not bridge_core.verify_answer(ENVELOPE_TEXT, sent_sha, h)
        assert not bridge_core.verify_answer(RAW_ANSWER, sent_sha, h)
        assert bridge_core.verify_answer("другой ответ", sent_sha, h)
    finally:
        bridge_core.soft_log = saved_log


def test_cmd_send_attach_wait_records_verified_answer_sha():
    _clean_state()
    saved_log = _log_to_fixture("test_log_a4c_record.jsonl")
    f = FIX / "a4c_file.txt"
    f.write_text("контент", encoding="utf-8")
    saved_run = bridge_core.run
    try:
        bridge_core.run = _mock_run(ENVELOPE_TEXT)
        r = bridge_core.cmd_send_attach_wait(paths=[str(f)], text=SENT, timeout=1)
        assert r.get("ok") is True and r.get("answer_verified") is True, r
        # A4C(б): sha проверенного ответа записан (та же нормализация, что в verify_answer)
        expected = bridge_core.sha(bridge_core.canonical_text(ENVELOPE_TEXT))
        assert r.get("answer_sha256") == expected, r
        assert bridge_core.get_state().get("last_answer_sha") == expected, "record_answer_sha не вызван"
    finally:
        bridge_core.run = saved_run
        bridge_core.soft_log = saved_log


if __name__ == "__main__":
    for fn in [test_canonical_text_single_normalization,
               test_record_answer_sha_and_verify_answer_use_same_normalization,
               test_cmd_send_attach_wait_records_verified_answer_sha]:
        fn()
        print("ok", fn.__name__)
