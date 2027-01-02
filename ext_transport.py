# -*- coding: utf-8 -*-
r"""MV3-транспорт chrome_kilo_bridge: очередь задач в памяти (1 задача на tab_id).

Эндпоинты пульта (bridge_http): GET /api/ext/poll (long-poll 20 с, 204 по таймауту),
POST /api/ext/result (task_id, status, payload). При transport_mode == "ext" ветки
bridge_core.run/ cmd_tabs / launch / tab_open идут сюда; CDP (cdp_chrome) остаётся fallback.
При импорте регистрируется register_transport("ext", ext_transport).
Дедуп и policy — через bridge_core (источник истины); файловую систему расширение не читает:
base64-чанки ≤4 МБ, sha256 сверяется на пульте после сборки.
Запуск как часть пульта: python -X utf8 bridge_http.py
"""
import hashlib
import json
import mimetypes
import pathlib
import threading
import time
import uuid

import bridge_core

MAX_WAIT = 20
DEFAULT_TIMEOUT = 10.0
EXT_DEADLINE = 28.0
ATTACH_DEADLINE = 36.0
LEASE_TTL = 32.0
ATTACH_LEASE_TTL = 40.0
# C1 (пакет 31.12.2026): отдельный lease/deadline для read (долгая генерация >28 с);
# короткие задачи keep EXT_DEADLINE=28/LEASE_TTL=32.
READ_LEASE_TTL = 120.0
READ_TIMEOUT = 30.0
READ_STABILIZE_INTERVAL = 0.6
# A6 (пакет 31.12.2026): TTL-очистка TASKS/EVENTS (раньше чистились только SEEN/TAB_EVENTS/PENDING)
TASKS_TTL = 600.0
# D2 (пакет 31.12.2026): ext-путь — валидация <=4 МБ ДО enqueue (тот же лимит чанка, что у _files_payload)
ATTACH_EXT_MAX_FILE_BYTES = 4 * 1024 * 1024

TASKS = {}
PENDING = {}
SEEN = {}
EVENTS = {}
TAB_EVENTS = {}
POLLS_ACTIVE = 0
_LOCK = threading.Lock()


def max_polls():
    return int(bridge_core.load_config().get("max_concurrent_polls", 12))


def _files_payload(paths, chunk_max=4 * 1024 * 1024):
    """Файлы -> JSON-serializable чанки base64 (расширение ФС не читает, SPEC §3.5).
    Пофайловые статусы (attach_status) считает движок bridge_core — единый источник."""
    out = []
    stmap = {s["path"]: s["status"] for s in bridge_core.attach_statuses(list(paths))}
    for p in paths:
        blob = pathlib.Path(p).read_bytes()
        if len(blob) > chunk_max:
            return None, {"error": "ATTACHMENT_CHUNK_TOO_LARGE", "file": str(p), "limit_mb": 4}
        mime = mimetypes.guess_type(pathlib.Path(p).name)[0] or "application/octet-stream"  # D2: корректный mime
        out.append({"name": pathlib.Path(p).name, "mime": mime,
                    "sha256": hashlib.sha256(blob).hexdigest(),
                    "path": str(pathlib.Path(p).resolve()),
                    "status": stmap.get(str(pathlib.Path(p)), "UPLOAD_OK"),
                    "base64": __import__("base64").b64encode(blob).decode("ascii")})
    return out, None


def _seen(tab, client_id, url=None):
    t = str(tab or "")
    if not t:
        return None
    with _LOCK:  # A6: запись SEEN — под общим _LOCK
        rec = SEEN.setdefault(t, {"client_id": str(client_id or ""), "first_poll": bridge_core.utcnow()})
        rec["ts"] = time.time()
        rec["last_poll"] = bridge_core.utcnow()
        if url:
            rec["url"] = str(url)
        return t


def _require_target_domain():
    """Единый источник require_target_domain (policy.yaml, как в _target_check)."""
    pol, src = bridge_core.load_policy()
    if src == "loaded":
        return bool(pol.get("require_target_domain", True))
    return bool(bridge_core.load_config().get("require_target_domain", True))


def _check_target_locked(tab):
    """URL-гейт B1/B3: фактический URL вкладки против target_domain (policy.yaml).
    Вызывать только под _LOCK; публичный _target_check — с внутренним _LOCK (A6)."""
    require = _require_target_domain()
    if not require:
        return None
    dom = bridge_core.target_domain()
    url = str((SEEN.get(str(tab or "")) or {}).get("url") or "")
    if dom in url.lower():
        return None
    return url


def _target_check(tab):
    with _LOCK:  # A6: проверка SEEN под общим _LOCK
        return _check_target_locked(tab)


def _prune_seen_locked(max_age=180):
    """Удаляет вкладки, которые давно не опрашивались. Только под _LOCK."""
    now = time.time()
    for t in list(SEEN.keys()):
        if PENDING.get(t):
            continue
        if now - float(SEEN[t].get("ts", 0)) > max_age:
            SEEN.pop(t, None)
            TAB_EVENTS.pop(t, None)


def _prune_tasks_locked(max_age=TASKS_TTL):
    """A6: TTL-очистка TASKS/EVENTS — терминальные задачи не живут часами."""
    now = time.time()
    for tid in list(TASKS.keys()):
        task = TASKS[tid]
        if task.get("state") in ("done", "failed", "stale_after_reload") \
                and now - float(task.get("created_ts", now)) > max_age:
            TASKS.pop(tid, None)
            EVENTS.pop(tid, None)
            # фикс (находка ревьювера): снимается и PENDING[tab], иначе poll (:287)/enqueue (:173)
            # читают TASKS[pruned_tid] -> KeyError
            tab = task.get("tab_id")
            if PENDING.get(tab) == tid:
                PENDING.pop(tab, None)


def prune_seen(max_age=180):
    with _LOCK:
        _prune_seen_locked(max_age)


def prune_tasks(max_age=TASKS_TTL):
    with _LOCK:
        _prune_tasks_locked(max_age)


def enqueue(cmd, tab_id, payload=None, timeout=DEFAULT_TIMEOUT, trace_id=None):
    """Ядро->расширение: 1 задача на tab_id; ждёт result от /api/ext/result.
    A6 (TOCTOU, находки ревьювера): гейт SEEN/URL, дедup и создание задачи — под одним _LOCK."""
    tab = str(tab_id or "")
    if not tab:
        return {"cmd": cmd, "error": "NO TAB SELECTED — укажи ext tab_id из /api/tabs"}
    # §10 2.2.0 (телеметрия А): trace_id в точке входа enqueue, несётся по всему пути
    # (journal/poll/result); journal-запись — prefix ext_<idem_key>.
    idem = str((payload or {}).get("idem_key") or "")
    trace = trace_id or str((payload or {}).get("trace_id") or "") or bridge_core.gen_trace_id(idem or tab)
    digest = None
    ptext = (payload or {}).get("text")
    if ptext:
        digest = hashlib.sha256(str(ptext).encode("utf-8")).hexdigest()
    op = "ext_attach" if cmd == "attach_file" else "ext_result"
    lim = ATTACH_DEADLINE if cmd == "attach_file" else (READ_TIMEOUT if cmd == "read" else EXT_DEADLINE)
    wait_s = min(float(timeout), lim) if timeout else lim
    with _LOCK:
        _prune_tasks_locked()
        if tab not in SEEN:
            bridge_core.soft_log(op, "timeout=false error=PULT_UNAVAILABLE tab=" + tab, trace_id=trace)
            return {"cmd": cmd, "error": "PULT_UNAVAILABLE", "detail": "клиент ext ни разу не поллил (offline)"}
        actual = _check_target_locked(tab)
        if actual is not None:
            bridge_core.soft_log("target_guard", f"WRONG_TARGET_TAB tab={tab} actual_url={actual or '-'} expected={bridge_core.target_domain()}", trace_id=trace)
            if not actual:
                return {"cmd": cmd, "error": "TARGET_UNVERIFIED", "detail": "пустой URL вкладки", "tab_id": tab}
            return {"cmd": cmd, "error": "WRONG_TARGET_TAB", "actual_url": actual,
                    "expected_domain": bridge_core.target_domain(), "tab_id": tab}
        if digest:
            dup = bridge_core.recent_sent_sha(digest, tab_id=tab)
            if dup:
                bridge_core.soft_log(op, f"duplicate=true pre-journal sha={digest[:12]} tab={tab}", trace_id=trace, idem_key=idem or None)
                return {"cmd": cmd, "error": "DUPLICATE_SEND", "sha256": digest,
                        "note": "дедуп по sha256 в журнале (до записи)", "journal_time": dup.get("time_created"), "tab_id": tab}
        prev = PENDING.get(tab)
        if prev:
            st = TASKS[prev]["state"]
            if st == "stale_after_reload":
                if cmd != "read":
                    return {"cmd": cmd, "error": "DUPLICATE_SEND", "detail": f"task {prev} stale_after_reload"}
            else:
                return {"cmd": cmd, "error": "DUPLICATE_SEND", "detail": f"pending task {prev} on tab {tab}"}
        task = {"task_id": str(uuid.uuid4()), "state": "pending", "tab_id": tab,
                "created_ts": time.time(),  # A6: опора TTL-очистки TASKS/EVENTS
                 "trace_id": trace, "idem_key": idem or None, "sha": digest,
                "lease_deadline": time.monotonic() + (ATTACH_LEASE_TTL if cmd == "attach_file"
                                                       else (READ_LEASE_TTL if cmd == "read" else LEASE_TTL)),
                 "payload": {"cmd": cmd, "trace_id": trace, **(payload or {})}}
        TASKS[task["task_id"]] = task
        PENDING[tab] = task["task_id"]
        ev = EVENTS.setdefault(task["task_id"], threading.Event())
        TAB_EVENTS.setdefault(tab, threading.Event()).set()
        entry = {"event": ("ext_" + idem) if idem else f"ext_{cmd}", "ext_tab_id": tab,
                 "task_id": task["task_id"], "cmd": cmd,
                 "detail": json.dumps(task["payload"], ensure_ascii=False)[:200]}
        if digest:
            entry["sha"] = digest
        entry["trace_id"] = trace
        if idem:
            entry["idem_key"] = idem
        bridge_core.journal_append(entry)
    if not ev.wait(wait_s):
        bridge_core.soft_log(op, f"task_failed:ext_timeout task={task['task_id']}", trace_id=trace, idem_key=idem or None)
        with _LOCK:
            if TASKS[task["task_id"]]["state"] in ("pending", "inflight"):
                TASKS[task["task_id"]]["state"] = "failed"
            PENDING.pop(tab, None)
            TAB_EVENTS.pop(tab, None)
        task["result"] = {"status": "error", "payload": {"error": "EXT_TIMEOUT", "detail": "lease deadline"}}
        return {"cmd": cmd, "error": "EXT_TIMEOUT", "timeout": True, "task_id": task["task_id"]}
    with _LOCK:
        done = TASKS[task["task_id"]]
        state = done["state"]
    bridge_core.soft_log(op, "timeout=false task=" + task["task_id"] + " state=" + state,
                         trace_id=task.get("trace_id"), idem_key=task.get("idem_key"))
    res = done.get("result")
    if cmd == "read" and isinstance(res, dict) and isinstance(res.get("payload"), dict) and res["payload"].get("text"):
        raw = res["payload"]["text"]
        env = bridge_core.advisor_envelope(raw, source="ext:" + tab)
        extra = {k: v for k, v in res["payload"].items() if k not in ("text", "raw")}
        res = {"status": res.get("status"), "payload": {**env, "node": res["payload"].get("node"), **extra}}
    return {"cmd": cmd, "task_id": task["task_id"], "state": done["state"],
            "result": res, "ext_tab_id": tab}


def check_ext_version(hdr, tab=None):
    """V2 (ТЗ 31.12.2026): сверка заголовка X-Ext-Version с ext_version из build.json (build_info).
    Расхождение -> WARN EXT_VERSION_DRIFT; ответ не ломает. Пустой заголовок — не сверка."""
    hdr = str(hdr or "").strip()
    if not hdr:
        return None
    expected = str(bridge_core.build_info().get("version") or "").strip()
    if not expected or hdr == expected:
        return None
    bridge_core.soft_log("EXT_VERSION_DRIFT", f"hdr={hdr} expected={expected} tab={tab or '-'}", level="WARN")
    return {"hdr": hdr, "expected": expected}


def _poll_decision(task, op):
    """A4 (пакет 31.12.2026): повторный poll на inflight без op=resume -> STALE_TASK
    (повторная доставка задачи запрещена); op=resume -> stale_after_reload + execute:false.
    C1: poll/heartbeat на inflight read продлевает read-дедлайн (READ_LEASE_TTL)."""
    if task["state"] == "stale_after_reload":
        if op == "resume":
            task["execute"] = False
            return task
        return {"error": "STALE_TASK", "task_id": task["task_id"]}
    if task["state"] == "inflight":
        if (task.get("payload") or {}).get("cmd") == "read":
            task["lease_deadline"] = max(float(task.get("lease_deadline") or 0.0),
                                         time.monotonic() + READ_LEASE_TTL)
        if op == "resume":
            task["state"] = "stale_after_reload"
            task["execute"] = False
            return task
        return {"error": "STALE_TASK", "task_id": task["task_id"]}
    if task["state"] == "pending":
        task["state"] = "inflight"
    return task


def _delivery_guard_locked(tab):
    """B3 (пакет 31.12.2026): повторная сверка SEEN[tab].url с target_domain в МОМЕНТ доставки
    (poll/resume), не только при enqueue. Возвращает error-ответ при несовпадении или None."""
    actual = _check_target_locked(tab)
    if actual is None:
        return None
    bridge_core.soft_log("target_guard", f"B3 delivery tab={tab} actual_url={actual or '-'} expected={bridge_core.target_domain()}")
    if not actual:
        return {"error": "TARGET_UNVERIFIED", "detail": "пустой URL вкладки", "tab_id": tab}
    return {"error": "WRONG_TARGET_TAB", "actual_url": actual,
            "expected_domain": bridge_core.target_domain(), "tab_id": tab}


def poll(client_id, tab_id, wait=MAX_WAIT, op=None, url=None, ext_hdr=None):
    """Расширение->пульт: long-poll. None -> 204. Идемпотентность: та же pending-задача;
    inflight без resume не доставляется снова (A4 -> STALE_TASK/409 на пульте).
    B3: доставка только при повторной сверке URL; A6: TASKS/EVENTS чистятся по TTL."""
    global POLLS_ACTIVE
    prune_seen()
    prune_tasks()
    check_ext_version(ext_hdr, tab_id)
    tab = _seen(tab_id, client_id, url)
    if tab is None:
        return {"error": "нужен tab_id"}
    w = min(max(int(wait or MAX_WAIT), 1), MAX_WAIT)
    with _LOCK:
        if POLLS_ACTIVE >= max_polls():
            bridge_core.soft_log("ext_poll", f"error=TOO_MANY_POLLS active={POLLS_ACTIVE} limit={max_polls()}")
            return {"error": "TOO_MANY_POLLS", "limit": max_polls()}
        POLLS_ACTIVE += 1
    try:
        with _LOCK:
            tid = PENDING.get(tab)
            if tid:
                task = TASKS[tid]
                if task.get("lease_deadline") and time.monotonic() > task["lease_deadline"]:
                    task["state"] = "failed"
                    PENDING.pop(tab, None)
                    bridge_core.soft_log("ext_poll", f"lease_expired task={task['task_id']} tab={tab}",
                                         trace_id=task.get("trace_id"), idem_key=task.get("idem_key"))
                    return {"error": "LEASE_EXPIRED", "task_id": task["task_id"]}
                bad = _delivery_guard_locked(tab)  # B3: сверка при доставке
                if bad is not None:
                    return bad
                out = _poll_decision(task, op)
                if isinstance(out, dict) and out.get("error"):
                    bridge_core.soft_log("ext_poll", f"STALE_TASK task={task['task_id']} tab={tab} op={op or '-'}",
                                         trace_id=task.get("trace_id"), idem_key=task.get("idem_key"))
                    return out
                # §10 2.2.0 (телеметрия А): ext_task_received при доставке задачи расширению
                task["client_id"] = client_id
                bridge_core.soft_log("ext_task_received",
                                     f"task={task['task_id']} tab={tab} cmd={task['payload'].get('cmd')} client={client_id} post_factum=true",
                                     trace_id=task.get("trace_id"), idem_key=task.get("idem_key"))
                TAB_EVENTS.pop(tab, None)
                return out
            ev = TAB_EVENTS.setdefault(tab, threading.Event())
        if not ev.wait(w):
            bridge_core.soft_log("ext_poll", f"204 tab={tab} wait={w}")
            return None
        with _LOCK:
            tid = PENDING.get(tab)
            if not tid:
                bridge_core.soft_log("ext_poll", f"204 tab={tab}")
                return None
            task = TASKS[tid]
            if task.get("lease_deadline") and time.monotonic() > task["lease_deadline"]:
                task["state"] = "failed"
                PENDING.pop(tab, None)
                bridge_core.soft_log("ext_poll", f"lease_expired task={task['task_id']} tab={tab}",
                                     trace_id=task.get("trace_id"), idem_key=task.get("idem_key"))
                return {"error": "LEASE_EXPIRED", "task_id": task["task_id"]}
            bad = _delivery_guard_locked(tab)  # B3: сверка при доставке (после wake)
            if bad is not None:
                return bad
            out = _poll_decision(task, op)
            if isinstance(out, dict) and out.get("error"):
                bridge_core.soft_log("ext_poll", f"STALE_TASK task={task['task_id']} tab={tab} op={op or '-'}",
                                     trace_id=task.get("trace_id"), idem_key=task.get("idem_key"))
                return out
            # §10 2.2.0 (телеметрия А): ext_task_received при доставке задачи расширению
            task["client_id"] = client_id
            bridge_core.soft_log("ext_task_received",
                                 f"task={task['task_id']} tab={tab} cmd={task['payload'].get('cmd')} client={client_id} post_factum=true",
                                 trace_id=task.get("trace_id"), idem_key=task.get("idem_key"))
            TAB_EVENTS.pop(tab, None)
            bridge_core.soft_log("ext_poll", f"task={task['task_id']} tab={tab}",
                                 trace_id=task.get("trace_id"), idem_key=task.get("idem_key"))
            return out
    finally:
        with _LOCK:
            POLLS_ACTIVE -= 1


def submit_result(task_id, status, payload=None):
    with _LOCK:
        task = TASKS.get(str(task_id or ""))
        if task is None:
            return {"error": "UNKNOWN_TASK", "task_id": task_id}
        branch = task["state"]
        if branch == "done":
            pass
        elif branch == "stale_after_reload":
            PENDING.pop(task["tab_id"], None)
            TAB_EVENTS.pop(task["tab_id"], None)
        else:
            task["state"] = "done"
            task["result"] = {"status": str(status or ""), "payload": payload}
            PENDING.pop(task["tab_id"], None)
            TAB_EVENTS.pop(task["tab_id"], None)
            # PROBE_ORDER: свежесть chat_state ДО EVENTS.set() (иначе probe видит stale ts);
            # null/отсутствие chat_state тоже пишется (null+ts), а не только truthy.
            if isinstance(payload, dict):
                bridge_core.record_chat_state(task["tab_id"], payload.get("chat_state"),
                                              payload.get("message_count"))
            EVENTS.setdefault(task["task_id"], threading.Event()).set()
    tkw = {"trace_id": task.get("trace_id"), "idem_key": task.get("idem_key")}
    if branch == "done":
        bridge_core.soft_log("ext_result", f"duplicate=true task={task['task_id']}", **tkw)
        return {"ok": True, "duplicate": True}
    if branch == "stale_after_reload":
        bridge_core.soft_log("ext_result", f"stale=true tab_unblocked task={task['task_id']}", **tkw)
        return {"error": "STALE_TASK", "detail": "повторная отправка запрещена (F5 без генерации)"}
    if isinstance(payload, dict) and payload.get("error") == "ext_timeout":
        bridge_core.soft_log("ext_result", f"task_failed:ext_timeout task={task['task_id']}", **tkw)
    elif isinstance(payload, dict) and payload.get("error"):
        bridge_core.soft_log("ext_result", f"error={payload['error']} task={task['task_id']}", **tkw)
    # §10 2.2.0 (телеметрия А): ext_task_done / ext_task_errored (state=error), поля контракта
    dur_ms = int((time.time() - float(task.get("created_ts") or time.time())) * 1000)
    err = str((payload or {}).get("error") or "") or ("error" if str(status or "").lower() == "error" else "")
    a_sha = hashlib.sha256(str((payload or {}).get("text") or "").encode("utf-8")).hexdigest() if (payload or {}).get("text") else str(task.get("sha") or "")
    tfields = (f" status={status} err_kind={bridge_core._err_kind('ERROR' if err else 'INFO', 'ext_task', err)}"
               f" client={task.get('client_id') or '-'} ext_version={(task.get('payload') or {}).get('ext_version') or '-'}"
               f" duration_ms={dur_ms} answer_sha256={a_sha} post_factum=true")
    if err:
        bridge_core.soft_log("ext_task_errored", f"task={task['task_id']} state=error{tfields}", **tkw)
    else:
        bridge_core.soft_log("ext_task_done", f"task={task['task_id']}{tfields}", **tkw)
    bridge_core.soft_log("ext_result", f"ok task={task['task_id']} status={status}", **tkw)
    return {"ok": True, "task_id": task["task_id"], "state": "done"}


def ext_transport(cmd, **kw):
    if cmd == "tabs":
        sel = bridge_core.get_state().get("selected_tab")
        prune_seen()
        prune_tasks()
        dom = bridge_core.target_domain()
        require = _require_target_domain()
        with _LOCK:  # A6: чтение SEEN под общим _LOCK
            tabs = [{"tab_id": t, "client_id": r["client_id"], "last_poll": r["last_poll"],
                     "actual_url": str(r.get("url") or ""),
                     "target_ok": (not require) or dom in str(r.get("url") or "").lower()}
                    for t, r in SEEN.items()]
            out = {"cmd": "tabs", "tabs": tabs, "selected_tab": sel, "transport": "ext",
                   "target_domain": dom}
            if require and sel and dom not in str((SEEN.get(str(sel)) or {}).get("url") or "").lower():
                out["error"] = "WRONG_TARGET_TAB"
                out["actual_url"] = str((SEEN.get(str(sel)) or {}).get("url") or "")
        return out
    if cmd == "no_tab_error":
        return {"error": "NO TAB SELECTED — укажи ext tab_id из /api/tabs"}
    if cmd == "ext_result":
        return submit_result(kw.get("task_id"), kw.get("status"), kw.get("payload"))
    if cmd == "attach_file":
        paths = list(kw.get("paths") or [kw.get("path")])
        # D2 (пакет 31.12.2026): для ext-пути валидация <=4 МБ ДО enqueue
        valid, split, verr = bridge_core._attach_validate(paths,
                                                          max_bytes_override=ATTACH_EXT_MAX_FILE_BYTES,
                                                          allow_split=False)
        if verr:
            return {"cmd": cmd, "error": verr["error"], "detail": verr.get("detail", ""),
                    "limit_mb": verr.get("limit_mb")}
        files, err = _files_payload(valid or paths)
        if err:
            return {"cmd": cmd, "error": err["error"], "detail": err.get("detail", "")}
        return enqueue(cmd, kw.get("tab"), {"files": files, "text": kw.get("text"),
                                            "paths": [f["path"] for f in files]}, kw.get("timeout"),
                        kw.get("trace_id"))
    if cmd == "chip_remove":
        return enqueue(cmd, kw.get("tab"), {"name": kw.get("name")}, kw.get("timeout"), kw.get("trace_id"))
    if cmd == "read":
        pl = dict(kw.get("payload") or {})
        if kw.get("trace_id"):
            pl["trace_id"] = kw["trace_id"]
        return read_stabilized(kw.get("tab"), kw.get("timeout"), pl)
    payload = {k: v for k, v in kw.items() if k not in ("tab", "timeout", "config", "capability")}
    return enqueue(cmd, kw.get("tab"), payload, kw.get("timeout") or DEFAULT_TIMEOUT)


def read_stabilized(tab, timeout=None, payload=None, interval=READ_STABILIZE_INTERVAL):
    """C3 (пакет 31.12.2026): read опрашивается до стабилизации — 2 одинаковых sha подряд
    или явный стоп-маркер payload['stabilized']. Отдельный таймаут на генерацию (READ_TIMEOUT).
    Без стабилизации — явная ошибка READ_NOT_STABILIZED, а не последний снимок молча."""
    limit = min(float(timeout or READ_TIMEOUT), READ_TIMEOUT)
    interval = max(0.1, float(interval))
    deadline = time.monotonic() + limit
    prev = None
    last = None
    last_snap = ""
    while time.monotonic() < deadline:
        res = enqueue("read", tab, payload, timeout=min(deadline - time.monotonic(), limit))
        last = res
        err = res.get("error") if isinstance(res, dict) else None
        if err == "EXT_TIMEOUT":
            if time.monotonic() < deadline:
                time.sleep(min(interval, deadline - time.monotonic()))
                continue
            break
        if err:
            return res
        pay = (res.get("result") or {}).get("payload") or {}
        raw = str(pay.get("raw") or pay.get("text") or "")
        if not raw:
            continue
        last_snap = raw
        h = bridge_core.sha(raw)
        bridge_core.record_answer_sha(raw)
        if pay.get("stabilized") is True or prev == h:
            return {**res, "stabilized": True, "answer_sha256": h}
        prev = h
        if time.monotonic() < deadline:
            time.sleep(min(interval, deadline - time.monotonic()))
    return {**(last or {}), "stabilized": False, "error": "READ_NOT_STABILIZED",
            "code": 1005, "detail": "read не стабилизировался: нет двух одинаковых sha подряд и нет стоп-маркера",
            "timeout": limit, "last_seen": last_snap[:160]}


def stale_on_resume(tab_id):
    """F5-resume: inflight-задача вкладки -> stale_after_reload (повтор запрещён).
    A6: работа с PENDING/TASKS — под общим _LOCK (закрыта TOCTOU-зона ревьювера)."""
    tab = str(tab_id or "")
    with _LOCK:
        tid = PENDING.get(tab)
        if tid and TASKS[tid]["state"] == "inflight":
            TASKS[tid]["state"] = "stale_after_reload"
            bridge_core.soft_log("ext_result", f"stale_after_reload task={tid} tab={tab}")
            return TASKS[tid]
    return None


bridge_core.register_transport("ext", ext_transport)
