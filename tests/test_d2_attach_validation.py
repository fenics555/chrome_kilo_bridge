# -*- coding: utf-8 -*-
"""D2 (пакет 31.12.2026): ext-путь — валидация <=4 МБ ДО enqueue (не 50 МБ как CDP-лимит),
корректный mime в _files_payload (не хардкод text/plain). Mock, без сети/Chrome:
чистые реестры ext_transport, логи — в fixture, не в реальный outputs.log."""
import json
import sys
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
    bridge_core.STATE_PATH = FIX / "test_state_d2.json"
    bridge_core.JOURNAL_PATH = FIX / "test_journal_d2.jsonl"
    bridge_core.JOURNAL_PATH.write_text("")
    bridge_core.POLICY_PATH = POLICY
    ext_transport._seen(tab, "mock", TARGET_URL)
    return tab


def test_ext_path_rejects_file_over_4mb_before_enqueue():
    tab = _clean("81")
    saved_log = _log_to_fixture("test_log_d2.jsonl")
    try:
        big = FIX / "d2_big_over_4mb.png"
        big.write_bytes(b"x" * (4 * 1024 * 1024 + 1))
        res = ext_transport.ext_transport("attach_file", paths=[str(big)], tab=tab, timeout=1)
        assert res.get("error") == "ATTACHMENT_CHUNK_TOO_LARGE", res
        assert res.get("limit_mb") == 4, res
        # fail-fast ДО enqueue: задача не создана
        assert tab not in ext_transport.PENDING, ext_transport.PENDING
        assert len(ext_transport.TASKS) == 0, ext_transport.TASKS
    finally:
        bridge_core.soft_log = saved_log


def test_file_under_4mb_passes_validation_and_mime_is_correct():
    tab = _clean("82")
    saved_log = _log_to_fixture("test_log_d2.jsonl")
    try:
        png = FIX / "d2_small.png"
        png.write_bytes(b"\x89PNG" + b"z" * 64)
        out, split, err = bridge_core._attach_validate([str(png)],
                                                        max_bytes_override=4 * 1024 * 1024,
                                                        allow_split=False)
        assert err is None and out == [str(png)], err
        files, perr = ext_transport._files_payload([str(png)])
        assert perr is None and files[0]["mime"] == "image/png", files[0]
        txt = FIX / "d2_small.txt"
        txt.write_text("текст", encoding="utf-8")
        files, perr = ext_transport._files_payload([str(txt)])
        assert perr is None and files[0]["mime"] == "text/plain", files[0]
    finally:
        bridge_core.soft_log = saved_log


if __name__ == "__main__":
    for fn in [test_ext_path_rejects_file_over_4mb_before_enqueue,
               test_file_under_4mb_passes_validation_and_mime_is_correct]:
        fn()
        print("ok", fn.__name__)
