# -*- coding: utf-8 -*-
# E4-тест: HTTP-мост (11523, чтобы не мешать живому 11520).
# Проверяет: GET /api/status, POST /api/pause, POST /api/resume, GET /api/journal,
# GET /api/tabs (ожидаем "CDP unavailable" без реального Chrome) + CORS. Вывод зелёный.
import json
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bridge_core  # noqa: E402
import bridge_http  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
FIX.mkdir(exist_ok=True)
bridge_core.STATE_PATH = FIX / "test_state.json"
bridge_core.JOURNAL_PATH = FIX / "test_journal_http.jsonl"
cfg = dict(bridge_core.DEFAULT_CONFIG)
cfg["cdp_port"] = 1          # заведомо закрытый порт: детерминированный "CDP unavailable"
cfg["dry_run"] = True
OFFCFG = FIX / "test_config_http.json"
OFFCFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
bridge_core.CONFIG_PATH = OFFCFG

PORT = 11523
GREEN, RED, OFF = "\033[32m", "\033[31m", "\033[0m"
FAILED = 0
TOTAL = 0


def emit(s):
    sys.stdout.buffer.write((s + "\n").encode("utf-8"))


def check(name, cond, evidence=""):
    global FAILED, TOTAL
    TOTAL += 1
    if cond:
        emit(f"{GREEN}[OK]{OFF} {name}" + (f" -> {evidence}" if evidence else ""))
    else:
        FAILED += 1
        emit(f"{RED}[FAIL]{OFF} {name}" + (f" -> {evidence}" if evidence else ""))


def get(path):
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=5) as r:
        return r.status, r.headers, json.loads(r.read().decode("utf-8"))


def post(path, body):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}",
                                 data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status, r.headers, json.loads(r.read().decode("utf-8"))


def main():
    srv = bridge_http.make_server(PORT)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    time.sleep(0.2)
    try:
        st, hdr, r = get("/api/status")
        check("GET /api/status", st == 200 and r.get("ok") and
              r.get("status", {}).get("tool") == "chrome_kilo_bridge",
              f"paused={r.get('status', {}).get('paused')} window_pct={r.get('status', {}).get('window_pct')}")
        check("CORS-заголовки", hdr.get("Access-Control-Allow-Origin") == "*",
              hdr.get("Access-Control-Allow-Origin") or "-")
        _, _, r = post("/api/pause", {"reason": "E4-тест"})
        res = r.get("result") or r
        check("POST /api/pause", r.get("ok") and res.get("state", {}).get("paused") is True,
              f"reason={res.get('state', {}).get('pause_reason')}")
        _, _, r = post("/api/resume", {})
        res = r.get("result") or r
        check("POST /api/resume", r.get("ok") and res.get("state", {}).get("paused") is False,
              str(res.get("state", {}).get("paused")))
        _, _, r = get("/api/journal?limit=10")
        ev = (r.get("result") or {}).get("entries") or []
        check("GET /api/journal", r.get("ok") and any(e.get("event") == "pause" for e in ev),
              f"entries={len(ev)}")
        _, _, r = get("/api/tabs")
        res = r.get("result") or r
        check("GET /api/tabs (без Chrome)", res.get("tabs") == [] and res.get("error") == "CDP unavailable",
              str(res)[:120])
    finally:
        srv.shutdown()
    emit(f"{GREEN if not FAILED else RED}[ИТОГ]{OFF} {TOTAL - FAILED}/{TOTAL} зелёных, FAILED={FAILED}")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
