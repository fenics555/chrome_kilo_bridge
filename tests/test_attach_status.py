# -*- coding: utf-8 -*-
"""attach_status пофайловый (дефект Ц3): статусы UPLOAD_OK|UNSUPPORTED_FORMAT|SIZE_EXCEEDED|
UPLOAD_ERROR|UPLOAD_TIMEOUT; fail-fast ДО исполнения transport (до клика).
Python-сторона — детерминированно; JS-сторона — контрактные маркеры в content.js."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge_core  # noqa: E402

TMP = ROOT / "tests" / "_tmp_attach_status"
STATUS_ENUM = {"UPLOAD_OK", "UNSUPPORTED_FORMAT", "SIZE_EXCEEDED", "UPLOAD_ERROR", "UPLOAD_TIMEOUT"}


def _mk():
    TMP.mkdir(exist_ok=True)
    good = TMP / "good.txt"
    good.write_text("ok\n", encoding="utf-8")
    bad_ext = TMP / "weird.zzz"
    bad_ext.write_bytes(b"\x00\x01\x02\x03\xff\xfe not utf-8")
    big = TMP / "big.bin"
    big.write_bytes(b"x" * 200)  # превысит уменьшенный лимит cfg ниже
    return good, bad_ext, big


def test_per_file_statuses():
    good, bad_ext, big = _mk()
    cfg = dict(bridge_core.DEFAULT_CONFIG)
    cfg["attach_max_file_bytes"] = 100
    st = bridge_core.attach_statuses([str(good), str(bad_ext), str(big)], cfg)
    by = {s["name"]: s["status"] for s in st}
    assert set(by.values()) <= STATUS_ENUM, by
    assert by["good.txt"] == "UPLOAD_OK", by
    assert by["weird.zzz"] == "UNSUPPORTED_FORMAT", by
    assert by["big.bin"] == "SIZE_EXCEEDED", by


def test_fail_fast_before_transport_and_before_click():
    good, bad_ext, _big = _mk()
    # transport не зарегистрирован: если бы fail-fast не сработал, был бы "ext transport not registered"
    res = bridge_core.cmd_send_files([str(good), str(bad_ext)])
    assert res.get("error") == "ATTACH_FAILED", res
    att = res.get("attachments") or []
    assert any(a.get("status") == "UNSUPPORTED_FORMAT" for a in att), res
    # движок не вызывался (run не дошёл до transport)
    assert "executed" not in res


def test_js_contract_markers():
    js = (ROOT / "extension" / "content.js").read_text(encoding="utf-8")
    for marker in ("UPLOAD_OK", "UNSUPPORTED_FORMAT", "SIZE_EXCEEDED", "UPLOAD_ERROR",
                   "UPLOAD_TIMEOUT", "ATTACH_FAILED", "removeBadChip", "localFileStatus"):
        assert marker in js, f"content.js нет контракта: {marker}"
    assert "waitChipsReady" in js and "statuses" in js
    sel = (ROOT / "extension" / "selectors.json").read_text(encoding="utf-8")
    assert "attach_rules" in sel and "chat_state_rules" in sel


if __name__ == "__main__":
    for fn in [test_per_file_statuses, test_fail_fast_before_transport_and_before_click,
               test_js_contract_markers]:
        fn()
        print("ok", fn.__name__)
