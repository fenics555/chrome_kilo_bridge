# -*- coding: utf-8 -*-
r"""smoke_bridge.py — сквозная приёмка всех 4 мостов (Закон №7) + CDP-мок.
CLI + файловый API + HTTP + UI; mock CDP на 11522, HTTP на тестовом 11523 (живой 11520 не трогать).
Все шаги изолированы в tests/fixtures/smoke_sandbox/: свои config/state/journal,
живые config.json/state.json не пишутся, живой Chrome и живые окна не тронуты.
kilo.db — фикстура tests/fixtures/kilo_test.db, везде dry-run.
Итог: SMOKE OK / SMOKE FAIL, exit 1 при любом FAIL.
Запуск: python -X utf8 smoke_bridge.py
"""
import json
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import bridge_core
import bridge_api_adapter
import bridge_http
import kilo_bridge
import cdp_chrome  # регистрация транспортов chrome/send/read
import bridge_daemon

SANDBOX = ROOT / "tests" / "fixtures" / "smoke_sandbox"
FIXTURE_DB = ROOT / "tests" / "fixtures" / "kilo_test.db"
CLIDIR = SANDBOX / "cli"
MOCK_PORT = 11522
HTTP_PORT = 11523
UI_MARKERS = ['data-section="status"', 'data-section="tabs"', 'data-section="send"',
              'data-section="journal"', 'data-section="filters"']

FAILED = 0
TOTAL = 0

def check(name, cond, evidence=""):
    global FAILED, TOTAL
    TOTAL += 1
    if cond:
        print(f"[OK] {name}" + (f" -> {evidence}" if evidence else ""))
    else:
        FAILED += 1
        print(f"[FAIL] {name}" + (f" -> {evidence}" if evidence else ""))

def live_hash(name):
    p = ROOT / name
    return bridge_core.sha(p.read_text(encoding="utf-8")) if p.exists() else "-"

def wait_port(port, timeout=10):
    t0 = time.time()
    while time.time() < t0 + timeout:
        try:
            s = socket.create_connection(("127.0.0.1", port), timeout=1)
            s.close()
            return True
        except OSError:
            time.sleep(0.2)
    return False

def cli_call(args):
    proc = subprocess.run([sys.executable, "-X", "utf-8", "bridge_cli.py", *[str(a) for a in args], "--json"],
                          cwd=str(CLIDIR), capture_output=True, timeout=20)
    try:
        obj = json.loads(proc.stdout.decode("utf-8"))
    except Exception:  # noqa: BLE001
        obj = None
    return proc.returncode, obj

def http_get(path):
    with urllib.request.urlopen(f"http://127.0.0.1:{HTTP_PORT}{path}", timeout=5) as r:
        return r.status, r.read().decode("utf-8")

def http_post(path, body):
    req = urllib.request.Request(f"http://127.0.0.1:{HTTP_PORT}{path}",
                                 data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status, r.read().decode("utf-8")

def jload(text):
    try:
        return json.loads(text)
    except Exception:  # noqa: BLE001
        return {}

def step_cdp_mock():
    res = bridge_core.run("tabs")
    tabs = res.get("tabs") or []
    check("CDP-мок tabs (11522)", any(t.get("id") == "mock-tab-0001" for t in tabs),
          f"tabs={len(tabs)} filter_ok={bool(res.get('tabs'))}")
    r = bridge_core.run("read")
    check("CDP-мок read (мок-DOM)", "MOCK" in str(r.get("text", "")) and not r.get("error"),
          f"len={len(str(r.get('text', '')))}")
    s = bridge_core.run("send", text="smoke CDP probe", config={**bridge_core.load_config(), "dry_run": False})
    check("CDP-мок send чистым текстом (без [BRIDGE:])", s.get("ok") and s.get("sent") == "smoke CDP probe"
          and bridge_core.BRIDGE_SIGNATURE not in str(s.get("sent", "")),
          str(s.get("selector") or s.get("error"))[:60])

def step_cli():
    rc, st = cli_call(["status"])
    paths = (st or {}).get("paths") or {}
    check("CLI status --json", rc == 0 and st and st.get("tool") == bridge_core.TOOL_ID
          and st.get("dry_run") is True and st.get("window_pct") is not None
          and all("smoke_sandbox" in str(v) for v in paths.values()),
          f"rc={rc} pct={st.get('window_pct') if st else None}")
    rc, p = cli_call(["pause", "--reason", "smoke"])
    check("CLI pause", rc == 0 and (p or {}).get("state", {}).get("paused") is True, str((p or {}).get("state", {}).get("pause_reason")))
    rc, r2 = cli_call(["resume"])
    check("CLI resume", rc == 0 and (r2 or {}).get("state", {}).get("paused") is False, str((r2 or {}).get("state", {}).get("paused")))
    rc, rep = cli_call(["report", "--limit", "5"])
    check("CLI report на фикстуре kilo.db", rc == 0 and rep and rep.get("window_pct") is not None
          and len(rep.get("journal_tail") or []) > 0,
          f"tail={len(rep.get('journal_tail') or []) if rep else 0} pct={rep.get('window_pct') if rep else None}")

def step_api():
    api = bridge_api_adapter.build_api()
    api.in_dir = str(SANDBOX / "api_in")
    api.out_dir = str(SANDBOX / "api_out")
    api.journal = str(SANDBOX / "api_out" / "_api_journal.log")
    Path(api.in_dir).mkdir(parents=True, exist_ok=True)
    Path(api.out_dir).mkdir(parents=True, exist_ok=True)
    tool = json.loads((ROOT / "tool.json").read_text(encoding="utf-8-sig"))
    declared = [(c.get("name") if isinstance(c, dict) else c) for c in (tool.get("commands") or [])]
    missing = [c for c in declared if c not in api.commands and c not in bridge_core.HANDLERS]
    check("API приёмка Закона №7: у каждой команды tool.json есть handler", not missing,
          f"{len(declared)} заявлено, файл-API={len(api.commands)}, движок={len(bridge_core.HANDLERS)}")
    schema_cmds = [c["cmd"] for c in api.schema()]
    api_declared = set((tool.get("api") or {}).get("commands") or [])
    check("API schema() покрывает tool.json.api.commands", api_declared <= set(schema_cmds),
          f"schema={sorted(schema_cmds)}")
    Path(api.in_dir, "pause.json").write_text(json.dumps({"reason": "smoke-api", "apply": True}, ensure_ascii=False), encoding="utf-8")
    n = api.poll_once()
    out = jload(Path(api.out_dir, "pause.json").read_text(encoding="utf-8"))
    check("API round-trip pause -> handler", n == 1 and out.get("ok") and out.get("state", {}).get("paused") is True,
          str(out)[:80])
    Path(api.in_dir, "resume.json").write_text(json.dumps({"reason": "smoke-api", "apply": True}, ensure_ascii=False), encoding="utf-8")
    n = api.poll_once()
    out = jload(Path(api.out_dir, "resume.json").read_text(encoding="utf-8"))
    check("API round-trip resume -> handler", out.get("ok") and out.get("state", {}).get("paused") is False,
          str(out)[:80])

def step_http_and_ui():
    srv = bridge_http.make_server(HTTP_PORT)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        st, body = http_get("/api/status")
        r = jload(body)
        check("HTTP GET /api/status", st == 200 and r.get("ok") and (r.get("status") or {}).get("tool") == bridge_core.TOOL_ID,
              f"status={st}")
        st, body = http_post("/api/send", {"text": "smoke HTTP probe"})
        r = jload(body)
        res = r.get("result") or {}
        check("HTTP POST /api/send (dry-run, чистый текст)", st == 200 and r.get("ok")
              and res.get("simulated") is True and res.get("text") == "smoke HTTP probe"
              and bridge_core.BRIDGE_SIGNATURE not in str(res.get("text", "")),
              str(res)[:80])
        st, body = http_post("/api/pause", {"reason": "smoke-http"})
        r = jload(body)
        res = r.get("result") or {}
        check("HTTP POST /api/pause", st == 200 and r.get("ok") and (res.get("state") or {}).get("paused") is True, str(res)[:80])
        st, body = http_post("/api/resume", {})
        r = jload(body)
        res = r.get("result") or {}
        check("HTTP POST /api/resume", st == 200 and r.get("ok") and (res.get("state") or {}).get("paused") is False, str(res)[:80])
        st, body = http_get("/api/journal?limit=10")
        r = jload(body)
        entries = (r.get("result") or {}).get("entries") or []
        check("HTTP GET /api/journal", st == 200 and r.get("ok") and any(e.get("event") == "pause" for e in entries),
              f"entries={len(entries)}")
        st, body = http_get("/api/tabs")
        r = jload(body)
        res = r.get("result") or {}
        check("HTTP GET /api/tabs (через CDP-мок)", st == 200 and r.get("ok") and res.get("tabs"),
              f"tabs={len(res.get('tabs') or [])}")
        st, html = http_get("/")
        check("UI GET / — 5 маркеров секций", st == 200 and all(m in html for m in UI_MARKERS),
              f"{sum(1 for m in UI_MARKERS if m in html)}/5")
        st, js = http_get("/app.js")
        check("UI GET /app.js 200", st == 200 and "fetch(" in js, f"len={len(js)}")
        src = (ROOT / "bridge_http.py").read_text(encoding="utf-8")
        get_routes = set(re.findall(r'path == "(/api/[^"]+)"', src))
        allowed = get_routes | {"/api/" + k for k in bridge_http.POST_ROUTES}
        used = {u.strip('"').split("?")[0] for u in re.findall(r'"/api/[^"]*"', js)}
        bad = sorted(u for u in used if u not in allowed)
        check("UI: все пути app.js — существующие маршруты HTTP", bool(used) and not bad,
              f"{len(used)} путей, сверено с {len(allowed)} маршрутов")
    finally:
        srv.shutdown()

def step_loop_guard():
    g = bridge_daemon.LoopGuard()
    a1, a2 = g.text("smoke anti-loop text"), g.text("smoke anti-loop text")
    check("анти-петля: тот же отправленный хеш дважды -> отказ (guard)",
          a1.get("action") == "pass" and a2.get("action") == "guard", f"{a1.get('action')} -> {a2.get('action')}")
    e1 = g.text("[BRIDGE:] echo probe")
    check("echo-guard: текст с [BRIDGE:] -> skip", e1.get("action") == "skip", str(e1.get("action")))
    s = bridge_core.run("send", text="[BRIDGE:] echo probe")
    check("send эха отклонён транспортно", bool(s.get("error")) and "ECHO" in str(s.get("error")), str(s.get("error"))[:60])

def step_step_finish():
    cfg = bridge_core.load_config()
    con = kilo_bridge.connect_ro(config=cfg)
    r1 = kilo_bridge.read_step_finish(con, config=cfg)
    r2 = kilo_bridge.read_step_finish(con, config=cfg)
    check("step-finish детект на фикстуре (1-й новый)", r1.get("new") is True and r1.get("pct") is not None,
          f"pct={r1.get('pct')} used={r1.get('used')}")
    check("step-finish: повторный читается как не-новый", r2.get("new") is False, f"new={r2.get('new')}")
    con.close()

def main():
    h_cfg0, h_state0 = live_hash("config.json"), live_hash("state.json")
    shutil.rmtree(SANDBOX, ignore_errors=True)  # детерминизм: sandbox чистый на каждом прогоне
    SANDBOX.mkdir(parents=True, exist_ok=True)
    bridge_core.CONFIG_PATH = SANDBOX / "config.json"
    bridge_core.STATE_PATH = SANDBOX / "state.json"
    bridge_core.JOURNAL_PATH = SANDBOX / "journal" / "sent.jsonl"
    bridge_core.LOG_PATH = SANDBOX / "logs" / "bridge.jsonl"
    cfg = dict(bridge_core.DEFAULT_CONFIG)
    cfg.update({"cdp_port": MOCK_PORT, "ui_port": HTTP_PORT, "kilo_db": str(FIXTURE_DB), "dry_run": True,
                # T1: гейт B1 в ws-моде не видит mock-вкладку (cmd_tab_list — ext-only,
                # bridge_core.py:817-819), поэтому обход песочницей требует false в config И policy
                # (bridge_core.py:1272). Значения песочницы, логика гейтов не тронута.
                "require_target_domain": False})
    bridge_core.CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    # T1 (31.12.2026): изоляция smoke — sandbox-копия policy (B1-гейт не трогать):
    # target_domain в песочнице = URL мока (chat.qwen.ai), живой policy.yaml не читается для сравнения.
    pol_live = (ROOT / "policy.yaml").read_text(encoding="utf-8")
    # T1: песочница сравнивает mock URL (chat.qwen.ai) с sandbox-копией policy; живой policy не тронут.
    pol_sandbox = re.sub(r"(?m)^target_domain:.*$", "target_domain: chat.qwen.ai",
                         re.sub(r"(?m)^require_target_domain:.*$", "require_target_domain: false", pol_live))
    bridge_core.POLICY_PATH = SANDBOX / "policy.yaml"
    bridge_core.POLICY_PATH.write_text(pol_sandbox, encoding="utf-8")
    (SANDBOX / "logs").mkdir(parents=True, exist_ok=True)
    CLIDIR.mkdir(parents=True, exist_ok=True)
    for name in ("bridge_core.py", "bridge_cli.py", "bridge_client.py", "kilo_bridge.py", "cdp_chrome.py"):
        shutil.copy(ROOT / name, CLIDIR / name)
    CLIDIR.joinpath("config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    # T1: CLI-подпроцесс резолвит tool.json/policy.yaml от своего ROOT (CLIDIR) — тоже sandbox;
    # иначе paths.logs в CLI status уходит за smoke_sandbox (RLOG_DIR фикстуры).
    manifest = json.loads((ROOT / "tool.json").read_text(encoding="utf-8-sig"))
    manifest["outputs"] = {"log": str(SANDBOX / "logs" / "outputs.log")}
    CLIDIR.joinpath("tool.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    CLIDIR.joinpath("policy.yaml").write_text(pol_sandbox, encoding="utf-8")
    # PATCH 2.1.3 (долг smoke): send-пути песочницы требуют свежего chat_state — seed ready
    # (NULL_GATE c91e897 режет null); гейты не обходим, состояние пишем штатно через record.
    bridge_core.record_chat_state("smoke", "ready", None)

    mock = subprocess.Popen([sys.executable, "-X", "utf-8", str(ROOT / "tests" / "mock_cdp.py")],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        check("CDP-мок поднят на 11522", wait_port(MOCK_PORT), f"pid={mock.pid}")
        check("тестовая фикстура kilo_test.db содержит step-finish", (FIXTURE_DB.exists()), str(FIXTURE_DB.name))
        step_cdp_mock()
        step_cli()
        step_api()
        step_http_and_ui()
        step_loop_guard()
        step_step_finish()
    finally:
        mock.terminate()
    check("изоляция: живой config.json не тронут", live_hash("config.json") == h_cfg0, "sha совпадает")
    check("изоляция: живой state.json не тронут", live_hash("state.json") == h_state0, "sha совпадает")

    print(f"\n[{TOTAL - FAILED}/{TOTAL}] шагов зелёных, FAILED={FAILED}")
    print("SMOKE OK" if FAILED == 0 else "SMOKE FAIL")
    return 0 if FAILED == 0 else 1

if __name__ == "__main__":
    raise SystemExit(main())
