# -*- coding: utf-8 -*-
"""C2 (пакет 31.12.2026): проверка ответа сравнивает sha(ответ) с sha ПОСЛЕДНЕГО ответа
ассистента до send (prev_answer_sha), а не только с sha(sent_text): старый ответ ассистента
вместо нового -> ANSWER_NOT_VERIFIED. Без сети/Chrome: mock run + чистый state."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge_core  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
FIX.mkdir(exist_ok=True)
SENT = "новое сообщение"
OLD_ANSWER = "старый ответ ассистента"


def _clean_state():
    bridge_core.STATE_PATH = FIX / "test_state_answer_verify.json"
    bridge_core.JOURNAL_PATH = FIX / "test_journal_answer_verify.jsonl"
    bridge_core.JOURNAL_PATH.write_text("")
    bridge_core.save_state({"paused": False, "pause_reason": "", "last_answer_sha": bridge_core.sha(OLD_ANSWER)})


def test_verify_answer_compares_prev_answer_sha():
    sent_sha = bridge_core.sha(SENT)
    prev_sha = bridge_core.sha(OLD_ANSWER)
    assert bridge_core.verify_answer("совершенно новый ответ", sent_sha, prev_sha)
    # тот же текст, что был последним ответом ассистента до send -> не верифицирован
    assert not bridge_core.verify_answer(OLD_ANSWER, sent_sha, prev_sha)
    # echo и пустой текст -> не верифицирован
    assert not bridge_core.verify_answer("[BRIDGE:] эхо", sent_sha, prev_sha)
    assert not bridge_core.verify_answer("", sent_sha, prev_sha)


def _mock_run(answers):
    def fake(cmd, **kw):
        if cmd == "attach_file":
            return {"cmd": cmd, "state": "done", "result": {}}
        if cmd == "send":
            return {"cmd": cmd, "ok": True}
        if cmd == "read":
            return {"cmd": cmd, "result": {"status": "ok", "payload": {"text": answers.get("read")}}}
        return {"error": "MOCK_NO_CMD", "cmd": cmd}
    return fake


def test_old_assistant_answer_yields_answer_not_verified():
    _clean_state()
    f = FIX / "c2_answer_file.txt"
    f.write_text("контент", encoding="utf-8")
    saved = bridge_core.run
    try:
        bridge_core.run = _mock_run({"read": OLD_ANSWER})
        r = bridge_core.cmd_send_attach_wait(paths=[str(f)], text=SENT, timeout=1)
        assert r.get("error") == "ANSWER_NOT_VERIFIED", r
    finally:
        bridge_core.run = saved


def test_new_answer_and_recorded_sha():
    _clean_state()
    f = FIX / "c2_answer_file.txt"
    f.write_text("контент", encoding="utf-8")
    saved = bridge_core.run
    try:
        bridge_core.run = _mock_run({"read": "новый ответ"})
        r = bridge_core.cmd_send_attach_wait(paths=[str(f)], text=SENT, timeout=1)
        assert r.get("ok") is True and r.get("answer_verified") is True, r
        # A4C(б): cmd_send_attach_wait записывает sha проверенного ответа (canonical)
        assert bridge_core.get_state().get("last_answer_sha") == bridge_core.sha("новый ответ"), "A4C(б): record_answer_sha на проверенном ответе"
    finally:
        bridge_core.run = saved
    # read (mock) сам не пишет sha, но record_answer_sha — опора C2:
    h = bridge_core.record_answer_sha("новый ответ")
    assert h == bridge_core.sha("новый ответ") and bridge_core.verify_answer("другой", bridge_core.sha(SENT), h)


if __name__ == "__main__":
    for fn in [test_verify_answer_compares_prev_answer_sha,
               test_old_assistant_answer_yields_answer_not_verified,
               test_new_answer_and_recorded_sha]:
        fn()
        print("ok", fn.__name__)
