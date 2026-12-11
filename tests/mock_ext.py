# -*- coding: utf-8 -*-
# SPEC §5: синтетический ext-тест на отдельном порту 11524 (mock-расширение).
# Матрица: poll->task->result, duplicate result, stale_after_reload, PULT_UNAVAILABLE,
# TOO_MANY_POLLS (max_concurrent_polls=12), ветки ext в tabs/launch/tab_open, daemon_threads.
# Живой пульт 11520 не трогать; изоляция — tests/fixtures/mock_ext_*.
import json
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys_path = str(ROOT)
import sys
sys.path.insert(0, sys_path)
import bridge_core  # noqa: E402
import bridge_http  # noqa: E402
import ext_transport  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
FIX.mkdir(exist_ok=True)
bridge_core.STATE_PATH = FIX / "mock_ext_state.json"
bridge_core.JOURNAL_PATH = FIX / "mock_ext_journal.jsonl"
cfg = dict(bridge_core.DEFAULT_CONFIG)
cfg["transport_mode"] = "ext"
cfg["dry_run"] = True
cfg["max_concurrent_polls"] = 12
OFFCFG = FIX / "mock_ext_config.json"
OFFCFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
bridge_core.CONFIG_PATH = OFFCFG

PORT = 11524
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


def get(path, timeout=5):
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=timeout) as r:
        if r.status == 204:
            return 204, None
        return r.status, json.loads(r.read().decode("utf-8"))


def post(path, body, timeout=5):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}",
                                 data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def main():
    srv = bridge_http.make_server(PORT)
    check("make_server: daemon_threads=True", srv.daemon_threads is True, str(srv.daemon_threads))
    check("ext_result в COMMANDS", "ext_result" in bridge_core.COMMANDS)
    check("транспорт ext зарегистрирован", "ext" in bridge_core._TRANSPORTS)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    time.sleep(0.2)
    try:
        # 1. poll без задачи -> 204; при этом вкладка 42 попадает в реестр SEEN.
        st, _ = get("/api/ext/poll?wait=1&client_id=mock&tab_id=42")
        check("GET /api/ext/poll без задачи -> 204", st == 204, f"status={st}")

        # 2. send (ядро) -> task по poll -> result -> ответ ядра.
        _, r = post("/api/tabs/select", {"tab_id": "42"})
        check("tab_select ext tab_id", (r.get("result") or r).get("state", {}).get("selected_tab") == "42")
        box = {}
        th = threading.Thread(target=lambda: box.update(bridge_core.run("send", text="эхо ext")))
        th.start()
        time.sleep(0.2)
        st, r = get("/api/ext/poll?wait=1&client_id=mock&tab_id=42")
        task = r.get("task") or {}
        check("poll->task (payload cmd=send)", st == 200 and task.get("payload", {}).get("cmd") == "send",
              f"task={task.get('task_id')} state={task.get('state')}")
        _, r2 = post("/api/ext/result", {"task_id": task.get("task_id"), "status": "ok",
                                        "payload": {"text": "ответ ext"}})
        th.join(timeout=5)
        res2 = r2.get("result") or r2
        core = box.get("result") or {}
        check("POST /api/ext/result -> ответ ядра", res2.get("ok") and not res2.get("duplicate")
              and core.get("payload", {}).get("text") == "ответ ext", str(core)[:120])

        # 2b. exec (обобщённая команда) -> task payload cmd=exec с args -> результат.
        box_exec = {}
        th_exec = threading.Thread(target=lambda: box_exec.update(bridge_core.run("exec", action="query", selector="body")))
        th_exec.start()
        time.sleep(0.2)
        st, r = get("/api/ext/poll?wait=1&client_id=mock&tab_id=42")
        task_exec = r.get("task") or {}
        payload_exec = task_exec.get("payload") or {}
        check("poll->task (payload cmd=exec)", payload_exec.get("cmd") == "exec"
              and (payload_exec.get("args") or {}).get("action") == "query",
              f"task={task_exec.get('task_id')}")
        post("/api/ext/result", {"task_id": task_exec.get("task_id"), "status": "ok",
                                 "payload": {"count": 1, "items": [{"tag": "body"}]}})
        th_exec.join(timeout=5)
        core_exec = box_exec.get("result") or {}
        check("exec query -> ответ ядра", "count" in json.dumps(core_exec, ensure_ascii=False), str(core_exec)[:160])

        # 3. duplicate result.
        _, r3 = post("/api/ext/result", {"task_id": task.get("task_id"), "status": "ok", "payload": None})
        res3 = r3.get("result") or r3
        check("duplicate result", res3.get("ok") and res3.get("duplicate") is True, str(res3))

        # 4. stale_after_reload: poll (SEEN) -> enqueue -> F5-resume inflight -> STALE_TASK -> DUPLICATE_SEND.
        check("poll до enqueue (SEEN) на 55 -> None", ext_transport.poll("mock", "55", 1) is None)
        ext_transport.enqueue("send", "55", {"text": "до F5"}, timeout=1)
        t55 = ext_transport.poll("mock", "55", 1)
        tsk = ext_transport.poll("mock", "55", 1, op="resume") or t55 or {}
        check("F5-resume -> stale_after_reload", tsk.get("state") == "stale_after_reload",
              f"task={tsk.get('task_id')}")
        r4 = ext_transport.submit_result(tsk.get("task_id"), "ok", None)
        check("result на stale -> STALE_TASK", r4.get("error") == "STALE_TASK", str(r4))
        r5 = ext_transport.enqueue("send", "55", {"text": "повтор"}, timeout=1)
        check("повтор send на stale -> DUPLICATE_SEND", r5.get("error") == "DUPLICATE_SEND", str(r5))

        # 5. PULT_UNAVAILABLE: вкладка, которую клиент ни разу не поллил.
        r6 = ext_transport.enqueue("send", "99", {"text": "x"}, timeout=1)
        check("offline-вкладка -> PULT_UNAVAILABLE", r6.get("error") == "PULT_UNAVAILABLE", str(r6))

        # 6. max_concurrent_polls = 12: 12 активных poll, 13-й -> TOO_MANY_POLLS.
        outs = []
        threads = [threading.Thread(target=lambda: ext_transport.poll("mock", "60", 1)) for _ in range(12)]
        for t in threads:
            t.start()
        time.sleep(0.3)
        r7 = ext_transport.poll("mock", "61", 1)
        outs.append(r7)
        for t in threads:
            t.join(timeout=5)
        check("13-й concurrent poll -> TOO_MANY_POLLS", r7.get("error") == "TOO_MANY_POLLS",
              f"limit={r7.get('limit')} active после={ext_transport.POLLS_ACTIVE}")

        # 7. ветки ext в tabs/launch/tab_open.
        f = FIX / "mock_att.txt"
        f.write_text("тест MAIN", encoding="utf-8")
        files, err = ext_transport._files_payload([str(f)])
        check("attach_file -> base64-чанк с sha256", err is None and len(files) == 1 and files[0]["sha256"]
              and len(files[0]["base64"]) > 8, f"sha={files[0]['sha256'][:12]}")
        check("chip_remove в COMMANDS", "chip_remove" in bridge_core.COMMANDS)
        _, r8 = get("/api/tabs")
        res8 = r8.get("result") or r8
        check("GET /api/tabs (ext)", res8.get("transport") == "ext" and any(t.get("tab_id") == "42" for t in res8.get("tabs", [])),
              f"tabs={len(res8.get('tabs', []))}")
        _, r9 = post("/api/chrome/launch", {})
        check("launch через ext -> NOT_APPLICABLE", (r9.get("result") or r9).get("error") == "NOT_APPLICABLE")
        r10 = bridge_core.run("tab_open", url="", timeout=1)
        check("tab_open без url -> NO_URL", r10.get("error") == "NO_URL", str(r10))
        box_t = {}
        th_t = threading.Thread(target=lambda: box_t.update(bridge_core.run("tab_open", url="https://example.com", timeout=1)))
        th_t.start()
        time.sleep(0.2)
        st_t, r_t = get("/api/ext/poll?wait=1&client_id=mock&tab_id=42")
        task_t = r_t.get("task") or {}
        check("tab_open -> task по poll", task_t.get("payload", {}).get("cmd") == "tab_open"
              and task_t.get("payload", {}).get("url") == "https://example.com", f"task={task_t.get('task_id')}")
        post("/api/ext/result", {"task_id": task_t.get("task_id"), "status": "ok",
                                 "payload": {"ok": True, "tab_id": "777"}})
        th_t.join(timeout=5)
        check("tab_open -> результат ядра", "777" in json.dumps(box_t.get("result") or {}, ensure_ascii=False),
              str(box_t.get("result"))[:120])
        box_l = {}
        th_l = threading.Thread(target=lambda: box_l.update(bridge_core.run("tab_list", timeout=1)))
        th_l.start()
        time.sleep(0.2)
        st_l, r_l = get("/api/ext/poll?wait=1&client_id=mock&tab_id=42")
        task_l = r_l.get("task") or {}
        check("tab_list -> task по poll", task_l.get("payload", {}).get("cmd") == "tab_list")
        post("/api/ext/result", {"task_id": task_l.get("task_id"), "status": "ok",
                                 "payload": {"ok": True, "tabs": [{"tab_id": "42"}]}})
        th_l.join(timeout=5)
        check("tab_list -> результат ядра", "tabs" in json.dumps(box_l.get("result") or {}, ensure_ascii=False))
        # 8. Замок 1 в ext-read: выход read обёрнут [ADVISOR_DATA ...], raw и sha256 — отдельно.
        box2 = {}
        th2 = threading.Thread(target=lambda: box2.update(bridge_core.run("read", tab="42")))
        th2.start()
        time.sleep(0.2)
        st4, r11 = get("/api/ext/poll?wait=1&client_id=mock&tab_id=42")
        task2 = r11.get("task") or {}
        _, r12 = post("/api/ext/result", {"task_id": task2.get("task_id"), "status": "ok",
                                          "payload": {"text": "ответ модели", "node": "div.mZJni"}})
        th2.join(timeout=5)
        pay = (box2.get("result") or {}).get("payload") or {}
        check("ext-read: обёртка ADVISOR_DATA + sha256, raw отдельно",
              "[ADVISOR_DATA" in pay.get("text", "") and pay.get("raw") == "ответ модели"
              and pay.get("sha256") == bridge_core.sha("ответ модели") and pay.get("untrusted") is True
              and pay.get("node") == "div.mZJni", str(pay)[:120])
        cj = (ROOT / "extension" / "content.js").read_text(encoding="utf-8")
        bg = (ROOT / "extension" / "background.js").read_text(encoding="utf-8")
        et = (ROOT / "ext_transport.py").read_text(encoding="utf-8")
        sel = (ROOT / "extension" / "selectors.json").read_text(encoding="utf-8")
        check("post-factum: content_present первичен", 'post_factum: "content_present"' in cj and '"primary": "content_present"' in sel)
        check("withLease: deadline 9 с, TTL 11 с", "EXT_DEADLINE_MS = 9000" in bg and "LEASE_TTL_MS = 11000" in bg and "async function withLease" in bg)
        check("ext_transport: task_failed:ext_timeout до pull-side", "EXT_DEADLINE = 9.0" in et and "task_failed:ext_timeout" in et)
        check("204 не продлевает lease", "lease_deadline" in et and 'time.monotonic() > task["lease_deadline"]' in et)
        check("poll без pending -> 204, не KeyError", "PENDING.get(tab)" in et and "TASKS[PENDING[tab]]" not in et)
    finally:
        srv.shutdown()
    emit(f"{GREEN if not FAILED else RED}[ИТОГ]{OFF} {TOTAL - FAILED}/{TOTAL} зелёных, FAILED={FAILED}")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
