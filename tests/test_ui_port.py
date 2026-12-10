# -*- coding: utf-8 -*-
# E5-тест: веб-пульт HTTP (порт 11523, живой 11520 не трогаем).
# Реальный Chrome и живые окна НЕ трогаем: config/state/journal redirected в fixtures,
# kilo_db указывает на отсутствующий файл (окно = н/д), dry-run симулирует тики.
# Проверяет: GET / с маркерами секций, GET /app.js, POST /api/config (только через
# bridge_core.save_config/_validate_settings), POST /api/daemon/start|stop, POST /api/tabs/select.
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
bridge_core.CONFIG_PATH = FIX / "test_config_ui.json"
bridge_core.STATE_PATH = FIX / "test_state_ui.json"
bridge_core.JOURNAL_PATH = FIX / "test_journal_ui.jsonl"
for p in (bridge_core.CONFIG_PATH, bridge_core.STATE_PATH, bridge_core.JOURNAL_PATH):
    if p.exists():
        p.unlink()
bridge_core.CONFIG_PATH.write_text(json.dumps({
    "cdp_port": 11599, "ui_port": 11520,
    "tab_filter": "gemini.google.com|aistudio|deepseek",
    "window_limit": 262144, "pause_pct": 85, "max_exchanges_per_min": 12,
    "chrome_profile": str(FIX / "no_profile"), "kilo_db": str(FIX / "no_such_window.db"),
    "dry_run": True, "daemon_interval": 1,
    "dom_selectors": ["[data-test-id=\"response-message\"]"],
    "input_selectors": ["textarea"],
}, ensure_ascii=False, indent=2), encoding="utf-8")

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
        return r.status, r.headers, r.read().decode("utf-8")


def getj(path):
    st, hdr, body = get(path)
    return st, hdr, json.loads(body)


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
        st, hdr, html = get("/")
        markers = [f'data-section="{s}"' for s in ("status", "tabs", "send", "journal", "filters")]
        check("GET / (HTML пульта)", st == 200 and "text/html" in (hdr.get("Content-Type") or "")
              and all(m in html for m in markers) and "app.js" in html,
              f"{st}, секции={len([m for m in markers if m in html])}/5")
        st, hdr, js = get("/app.js")
        check("GET /app.js (poll 3 с)", st == 200 and "javascript" in (hdr.get("Content-Type") or "")
              and "POLL_MS = 3000" in js and "/api/status" in js and "/api/journal" in js,
              f"{st}, POLL_MS={3000 if 'POLL_MS = 3000' in js else '-'}")

        _, _, r = post("/api/config", {"tab_filter": "gemini.google.com|E5-тест"})
        res = r.get("result") or r
        check("POST /api/config (tab_filter)", r.get("ok") and
              (res.get("config") or {}).get("tab_filter") == "gemini.google.com|E5-тест",
              f"changed={res.get('changed')}")
        _, _, r = getj("/api/config")
        check("GET /api/config подтверждает", ((r.get("result") or {}).get("config") or {}).get("tab_filter")
              == "gemini.google.com|E5-тест", str((r.get("result") or {}).get("config", {}).get("tab_filter")))
        _, _, r = post("/api/config", {"pause_pct": 200})
        res = r.get("result") or r
        check("POST /api/config — валидация (pause_pct 200 отклонён)",
              not r.get("ok") and "pause_pct" in str(res.get("error")), str(res.get("error")))

        _, _, r = post("/api/daemon/start", {"dry_run": True, "interval": 1})
        res = r.get("result") or r
        check("POST /api/daemon/start (dry-run)", r.get("ok") and res.get("status") == "started"
              and res.get("dry_run") is True, f"status={res.get('status')} dry_run={res.get('dry_run')}")
        time.sleep(1.4)
        _, _, r = getj("/api/daemon")
        d = r.get("result") or {}
        check("GET /api/daemon (тики симуляции)", d.get("running") and d.get("ticks") >= 1,
              f"ticks={d.get('ticks')} last={d.get('last')}")
        _, _, r = getj("/api/journal?limit=20")
        ev = (r.get("result") or {}).get("entries") or []
        check("Журнал: dry-run тик записан", any(e.get("event") == "exchange" and e.get("dry_run") is True for e in ev),
              f"entries={len(ev)}")
        _, _, r = post("/api/daemon/stop", {})
        res = r.get("result") or r
        check("POST /api/daemon/stop", r.get("ok") and res.get("status") == "stopped"
              and not res.get("running"), f"status={res.get('status')} ticks={res.get('ticks')}")

        _, _, r = post("/api/tabs/select", {"tab_id": "E5TAB1"})
        stt = bridge_core.get_state()
        check("POST /api/tabs/select пишет в state",
              r.get("ok") and stt.get("selected_tab") == "E5TAB1",
              f"selected_tab={stt.get('selected_tab')}")
        _, _, r = getj("/api/tabs")
        res = r.get("result") or r
        check("GET /api/tabs без реального Chrome", res.get("tabs") == []
              and res.get("error") == "CDP unavailable" and res.get("selected_tab") == "E5TAB1",
              f"error={res.get('error')}")
        _, _, r = getj("/api/status")
        s = r.get("status") or {}
        check("GET /api/status (dry-run + порог + выбранный tab)",
              s.get("dry_run") is True and s.get("pause_pct") == 85 and s.get("selected_tab") == "E5TAB1",
              f"dry_run={s.get('dry_run')} pause_pct={s.get('pause_pct')} pct={s.get('window_pct')}")
    finally:
        srv.shutdown()
    emit(f"{GREEN if not FAILED else RED}[ИТОГ]{OFF} {TOTAL - FAILED}/{TOTAL} зелёных, FAILED={FAILED}")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
