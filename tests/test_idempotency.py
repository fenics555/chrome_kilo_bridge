# -*- coding: utf-8 -*-
"""Мини-тест (б): идемпотентность по Эталону V3 §5 на изолированном FileApi (без живого моста).
done -> сохранённый ответ; конфликт params_hash -> 1003; in_flight -> 1003; failed -> повтор."""
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge_api_adapter  # noqa: E402

def put(api, obj):
    p = pathlib.Path(api.in_dir) / "c1.json"
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    api.poll_once()
    return json.loads((pathlib.Path(api.out_dir) / "c1.json").read_text(encoding="utf-8"))

def main():
    base = ROOT / "tests" / "_tmp_idem"
    base.mkdir(exist_ok=True)
    api = bridge_api_adapter.FileApi(base)
    calls = {"n": 0}
    def h(cmd):
        calls["n"] += 1
        return {"ok": True, "cmd": cmd.get("cmd"), "ran": calls["n"]}
    api.register("probe_write", h, read=False)
    assert api.idem_ttl == 86400, api.idem_ttl
    p1 = {"cmd": "probe_write", "apply": True, "idem_key": "k1", "x": 1}
    a1 = put(api, p1)
    assert a1.get("ok") and not a1.get("idempotent_replay") and a1.get("trace_id"), a1
    a2 = put(api, p1)
    assert a2.get("idempotent_replay") and a2.get("ran") == 1 and a2.get("ok"), a2
    a3 = put(api, dict(p1, x=2))
    assert a3.get("code") == 1003 and "mismatch" in str(a3.get("error")), a3
    p4 = {"cmd": "probe_write", "apply": True, "idem_key": "k2", "x": 1}
    with api._lock:
        api._idem["k2"] = {"state": "in_flight", "params_hash": api._params_hash(p4),
                           "result": None, "error": None, "start": time.time(), "end": None}
    a4 = put(api, p4)
    assert a4.get("code") == 1003 and "in-flight" in str(a4.get("error")), a4
    p5 = {"cmd": "probe_write", "apply": True, "idem_key": "k3", "x": 1}
    with api._lock:
        api._idem["k3"] = {"state": "failed", "params_hash": api._params_hash(p5),
                           "result": None, "error": "prev", "start": time.time(), "end": time.time()}
    a5 = put(api, p5)
    assert a5.get("ok") and a5.get("ran") == 2 and not a5.get("idempotent_replay"), a5
    a6 = put(api, {"cmd": "probe_write", "apply": True, "x": 9})
    assert a6.get("ok") and a6.get("trace_id") and a6.get("ran") == 3, a6
    print("[OK] idem: done_replay, params_conflict=1003, in_flight=1003, failed_retry, trace_id")

if __name__ == "__main__":
    main()
