# tests/acceptance.py — сквозная приёмка всех 4 мостов (CLI + HTTP + файловый API + UI-маркеры).
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bridge_core
import bridge_api_adapter

PORT = int((bridge_core.load_config().get("ui_port") or 11520))
BASE = f"http://127.0.0.1:{PORT}"
FAILED = []
CHECKED = 0


def emit(line):
    print(line, flush=True)


def http(method, path, body=None):
    global CHECKED
    CHECKED += 1
    try:
        req = urllib.request.Request(BASE + path, method=method)
        if body is not None:
            raw = body.encode("utf-8") if isinstance(body, str) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            req.add_header("Content-Type", "application/json")
            req.data = raw
        with urllib.request.urlopen(req, timeout=20) as r:
            code, text = r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        code, text = e.code, e.read().decode("utf-8")
    except Exception as exc:
        emit(f"[FAIL] {method} {path} -> exception: {exc}")
        FAILED.append(f"{method} {path}")
        return (None, str(exc))
    return code, text


def check(name, ok, detail=""):
    global CHECKED
    CHECKED += 1
    if ok:
        emit(f"[OK] {name} -> {detail}")
    else:
        emit(f"[FAIL] {name} -> {detail}")
        FAILED.append(name)


def cli(cmd, *args):
    global CHECKED
    CHECKED += 1
    argv = [sys.executable, "-X", "utf8", str(ROOT / "bridge_cli.py"), cmd, "--json", *args]
    p = subprocess.run(argv, capture_output=True, timeout=40)
    out = p.stdout.decode("utf-8", "replace").strip()
    try:
        res = json.loads(out)
    except ValueError:
        check(f"CLI {cmd}", False, f"не JSON: {out[:120]}")
        return None
    err = res.get("error")
    transport = str(res.get("transport_import_error") or "")
    ok = p.returncode in (0, 1) and not transport and ("error" not in res or str(err).startswith("NO ") or str(err).startswith("CDP "))
    check(f"CLI {cmd}", ok, (out[:120] if ok else out[:160]))
    return res


def file_api(cmd, body=None):
    global CHECKED
    CHECKED += 1
    api = bridge_api_adapter.API
    api.clean_api()
    payload = dict(body or {})
    with open(os.path.join(api.in_dir, f"{cmd}.json"), "w", encoding="utf-8", newline="") as fh:
        json.dump(payload, fh, ensure_ascii=False)
    api.poll_once()
    out_path = os.path.join(api.out_dir, f"{cmd}.json")
    if not os.path.exists(out_path):
        check(f"API file {cmd}", False, "нет ответа в api/out")
        return None
    res = json.load(open(out_path, encoding="utf-8"))
    err = str(res.get("error") or "")
    ok = res.get("ok") is True or err.startswith("NO ") or err.startswith("CDP ")
    check(f"API file {cmd}", ok, json.dumps(res, ensure_ascii=False)[:130])
    return res


def main():
    tool = json.loads((ROOT / "tool.json").read_text(encoding="utf-8-sig"))
    commands = [(c.get("name") if isinstance(c, dict) else c) for c in tool["commands"]]

    emit("=== HTTP ===")
    code, text = http("GET", "/api/status")
    check("HTTP GET /api/status", code == 200 and '"tool": "chrome_kilo_bridge"' in text, f"code={code}")
    code, text = http("POST", "/api/chrome/launch", {})
    check("HTTP POST /api/chrome/launch", code == 200, f"code={code} {text[:120]}")
    code, text = http("POST", "/api/tabs/open", {})
    check("HTTP POST /api/tabs/open (открыть вкладку)", code == 200, f"code={code} {text[:120]}")
    tabs = []
    for _ in range(60):
        code, text = http("GET", "/api/tabs")
        tabs = (json.loads(text).get("result") or {}).get("tabs") or []
        if tabs:
            break
        time.sleep(1)
    tab_id = tabs[0]["id"] if tabs else None
    check("HTTP GET /api/tabs (реальная вкладка)", code == 200 and bool(tab_id), f"code={code} tabs={len(tabs)}")
    code, text = http("POST", "/api/tabs/select", {"tab_id": tab_id})
    sel = json.loads(text).get("result") or {}
    check("HTTP POST /api/tabs/select (реальная вкладка)",
          code == 200 and (sel.get("state") or {}).get("selected_tab") == tab_id,
          f"code={code} {json.dumps(sel, ensure_ascii=False)[:120]}")
    code, text = http("POST", "/api/tabs/select", {})
    sel2 = json.loads(text).get("result") or {}
    check("HTTP POST /api/tabs/select без tab_id -> честная ошибка",
          code == 200 and str(sel2.get("error") or "").startswith("NO TAB SELECTED"),
          f"code={code} {json.dumps(sel2, ensure_ascii=False)[:120]}")
    code, text = http("GET", "/api/read")
    r = json.loads(text).get("result") or {}
    err = str(r.get("error") or "")
    footer = any(m in str(r.get("text", "")) for m in ("Условия использования", "Google LLC", "© 2026 Google"))
    check("HTTP GET /api/read (ответ модели, не футлер)",
          code == 200 and not footer and (r.get("text") or err.startswith("NO DOM MATCH")),
          f"code={code} {json.dumps(r, ensure_ascii=False)[:130]}")
    for path in ("/api/report", "/api/journal", "/api/config", "/api/daemon"):
        code, text = http("GET", path)
        body = json.loads(text)
        err = str((body.get("result") or {}).get("error") or "")
        check(f"HTTP GET {path}", code == 200 and body.get("ok") is not False, f"code={code} {err or 'ok'}")
    code, text = http("GET", "/")
    check("HTTP GET / (UI)", code == 200 and text.count('data-section=') == 5, f"code={code} sections=5")
    code, text = http("GET", "/app.js")
    check("HTTP GET /app.js", code == 200, f"code={code}")
    code, text = http("GET", "/favicon.ico")
    check("HTTP GET /favicon.ico", code == 204, f"code={code}")
    code, _ = http("GET", "/api/unknown")
    check("HTTP GET /api/unknown -> 404", code == 404, f"code={code}")
    code, text = http("POST", "/api/send", {"text": "acceptance"})
    check("HTTP POST /api/send", code == 200 and ('"simulated": true' in text or '"error": "NO ' in text or '"error": "CDP ' in text), f"code={code} {text[:110]}")
    for path, body in (("/api/pause", {"reason": "acceptance"}), ("/api/resume", {"reason": "acceptance"}),
                       ("/api/daemon/start", {"dry_run": True}), ("/api/daemon/stop", None),
                       ("/api/tabs/select", {"tab_id": tab_id}), ("/api/chrome/launch", None),
                       ("/api/config", {"pause_pct": 85})):
        code, text = http("POST", path, body)
        check(f"HTTP POST {path}", code == 200, f"code={code} {text[:110]}")
    code, _ = http("POST", "/api/send", "not json")
    check("HTTP POST /api/send bad json -> 400", code == 400, f"code={code}")

    emit("=== Файловый API (tool.json commands) ===")
    names = set(commands)
    sset = {c.get("cmd") for c in bridge_api_adapter.API.schema()}
    check("API schema == tool.json.commands (паритет в обе стороны, Эталон V3 §2)", names == sset,
          f"declared={sorted(names)}, schema={sorted(sset)}")
    for cmd in tool["api"]["commands"]:
        body = {"reason": "acceptance"} if cmd in ("pause", "resume") else ({"tab_id": tab_id} if cmd == "tab_select" else None)
        file_api(cmd, body)
    bridge_api_adapter.API.clean_api()

    emit("=== CLI ===")
    for cmd in commands:
        if cmd == "tab_select":
            if tab_id:
                cli(cmd, "--tab", tab_id)
            else:
                check("CLI tab_select", False, "нет реальной вкладки для выбора")
        elif cmd == "send":
            cli(cmd, "--text", "acceptance")
        else:
            cli(cmd)

    emit("=== UI (пути app.js против маршрутов HTTP) ===")
    js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    routes = set(bridge_http_routes())
    paths = sorted(set(p for p in __import__("re").findall(r"/api/[a-z/_]+", js)))
    missing = [p for p in paths if p not in routes]
    check("UI: все fetch-пути существуют", not missing, f"{len(paths)} путей, missing={missing}")

    emit(f"\n[ИТОГ] проверено ручек: {CHECKED}, FAILED={len(FAILED)}")
    if FAILED:
        emit("FAILED: " + "; ".join(FAILED))
        return 1
    emit("ACCEPTANCE OK")
    return 0


def bridge_http_routes():
    import bridge_http
    return {"/api/" + k for k in bridge_http.POST_ROUTES} | {"/api/status", "/api/read", "/api/report",
                                                             "/api/journal", "/api/config", "/api/daemon",
                                                             "/api/tabs", "/favicon.ico", "/", "/app.js"}


if __name__ == "__main__":
    raise SystemExit(main())
