# -*- coding: utf-8 -*-
r"""bridge_api_adapter.py — файловый API-мост chrome_kilo_bridge по формату дома.
Формат сверен с эталонами D:\AI\tools\llm_router\llm_router_api.py и
llm_router_api_adapter.py (только чтение, не правка): api\in\*.json -> api\out\*.json,
схема + poll + ротация out. У каждой команды tool.json есть handler; handler'ы вызывают
только bridge_core.run — дублирования логики нет.
Запуск (батник-сервер): python -X utf8 bridge_api_adapter.py
"""
import hashlib
import json
import os
import sys
import threading
import time

import bridge_client
import bridge_core

IDEM_TTL = 86400

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import kilo_bridge  # noqa: F401
    import cdp_chrome  # noqa: F401
    import bridge_daemon  # noqa: F401  суточный сторож (регистрация impl)
except Exception as exc:  # noqa: BLE001
    TRANSPORT_ERROR = str(exc)[:150]
else:
    TRANSPORT_ERROR = ""


class FileApi:
    def __init__(self, base_dir=None):
        self.base = base_dir or HERE
        self.in_dir = os.path.join(self.base, "api", "in")
        self.out_dir = os.path.join(self.base, "api", "out")
        self.settings_path = os.path.join(self.base, "config.json")
        self.journal = os.path.join(self.out_dir, "_api_journal.log")
        self.poll = 0.02
        self.keep_out = 200
        self.commands = {}
        self._lock = threading.Lock()
        with self._lock:
            self._idem = {}
        self.idem_ttl = IDEM_TTL
        for d in (self.in_dir, self.out_dir):
            os.makedirs(d, exist_ok=True)

    def _params_hash(self, params):
        body = {k: v for k, v in (params or {}).items() if k not in ("idem_key", "trace_id")}
        return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode("utf-8")).hexdigest()

    def _idem_begin(self, idem_key, params):
        """Эталон V3 §5: повтор/свежий in_flight — lookup СТРОГО под with self._lock.

        (None, None) — нет записи, помечено in_flight; (1003, msg) — конфликт params_hash
        или in_flight; ('hit', result) — done, вернуть сохранённый ответ; failed — повтор разрешён
        (запись переооружается в in_flight под тем же lock)."""
        h = self._params_hash(params)
        now = time.time()
        with self._lock:
            stale = [k for k, v in self._idem.items() if now - v.get("start", now) > self.idem_ttl]
            for k in stale:
                self._idem.pop(k, None)
            ent = self._idem.get(idem_key)
            if ent is None:
                self._idem[idem_key] = {"state": "in_flight", "params_hash": h,
                                        "result": None, "error": None, "start": now, "end": None}
                return (None, None)
            if ent.get("params_hash") != h:
                return (1003, "idem params mismatch")
            state = ent.get("state")
            if state == "in_flight":
                return (1003, "idem in-flight conflict")
            if state == "done":
                return ("hit", ent.get("result"))
            if state == "failed":
                self._idem[idem_key] = {"state": "in_flight", "params_hash": h,
                                        "result": None, "error": None, "start": now, "end": None}
                return (None, None)
            return (None, None)

    def _idem_finish(self, idem_key, ok, result=None, error=None):
        """in_flight -> done|failed, store СТРОГО под with self._lock (Эталон V3 §5)."""
        now = time.time()
        with self._lock:
            ent = self._idem.get(idem_key)
            if ent is None:
                return
            ent["state"] = "done" if ok else "failed"
            ent["result"] = dict(result) if isinstance(result, dict) else result
            ent["error"] = None if ok else str(error)
            ent["end"] = now

    def register(self, cmd, handler, read=True):
        self.commands[cmd] = (handler, read)

    def schema(self):
        """Контракт (Эталон V3 §2 + гейт bridge_check): schema() iterable — имена == registered
        commands; summary/params — из tool.json (SSOT). Обёртка {commands: [...]} — у handler'а."""
        manifest = bridge_core._manifest()
        by_name = {c.get("name"): c for c in manifest.get("commands") or [] if isinstance(c, dict)}
        return [
            {"cmd": k, "name": k, "read": r,
             "summary": (by_name.get(k) or {}).get("summary", ""),
             "params": (by_name.get(k) or {}).get("params", {"type": "object", "additionalProperties": False})}
            for k, (h, r) in self.commands.items()]

    def clean_api(self):
        for d in (self.in_dir, self.out_dir):
            for f in os.listdir(d):
                if f.endswith(".json"):
                    try:
                        os.remove(os.path.join(d, f))
                    except OSError:
                        pass

    def log(self, line):
        try:
            with open(self.journal, "a", encoding="utf-8") as fh:
                fh.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), line))
        except OSError as exc:
            bridge_core.soft_log("error", "journal write fail: %s" % str(exc)[:150])

    def _answer(self, fname, obj):
        tmp = os.path.join(self.out_dir, fname + ".tmp")
        try:
            with open(tmp, "w", encoding="utf-8", newline="") as fh:
                json.dump(obj, fh, ensure_ascii=False)
            os.replace(tmp, os.path.join(self.out_dir, fname + ".json"))
        except OSError as exc:
            self.log("answer fail %s: %s" % (fname, exc))

    def _rotate_out(self):
        files = [f for f in os.listdir(self.out_dir) if f.endswith(".json")]
        if len(files) <= self.keep_out:
            return
        files.sort(key=lambda f: os.path.getmtime(os.path.join(self.out_dir, f)))
        for f in files[:len(files) - self.keep_out]:
            try:
                os.remove(os.path.join(self.out_dir, f))
            except OSError:
                pass

    def _purge_stale_in(self, max_age=600):
        for f in os.listdir(self.in_dir):
            if not f.endswith((".json", ".tmp", ".busy", ".bad")):
                continue
            path = os.path.join(self.in_dir, f)
            try:
                if time.time() - os.path.getmtime(path) > max_age:
                    os.remove(path)
            except OSError:
                pass

    def poll_once(self):
        processed = 0
        for fname in sorted(os.listdir(self.in_dir)):
            if not fname.endswith(".json"):
                continue
            path = os.path.join(self.in_dir, fname)
            try:
                with open(path, encoding="utf-8-sig") as fh:
                    cmd = json.load(fh)
            except (OSError, ValueError) as exc:
                self._answer(fname[:-5], {"ok": False, "error": "bad json: %s" % str(exc)[:150]})
                try:
                    os.remove(path)
                except OSError:
                    pass
                processed += 1
                continue
            name = fname[:-5]
            obj = cmd if isinstance(cmd, dict) else {}
            cmd_name = obj.get("cmd") or name
            entry = self.commands.get(cmd_name)
            if entry is None:
                answer = {"ok": False, "error": "unknown command: %s" % cmd_name,
                          "commands": sorted(self.commands)}
            elif cmd_name in ("schema", "ping") or entry[1] or obj.get("apply") is True:
                if entry[1] or cmd_name in ("schema", "ping"):
                    try:
                        answer = entry[0](obj)
                    except Exception as exc:  # noqa: BLE001
                        answer = {"ok": False, "error": "handler: %s" % str(exc)[:150]}
                else:
                    trace_id = hashlib.sha256(("%s|%s" % (fname, time.time())).encode("utf-8")).hexdigest()[:12]
                    idem_key = obj.get("idem_key")
                    if idem_key:
                        state, cached = self._idem_begin(idem_key, obj)
                        if state == "hit":
                            answer = dict(cached or {})
                            answer["idempotent_replay"] = True
                        elif state == 1003:
                            answer = {"ok": False, "cmd": cmd_name, "error": cached,
                                      "code": 1003, "idempotent_replay": state == "failed"}
                        else:
                            try:
                                answer = entry[0](obj)
                            except Exception as exc:  # noqa: BLE001
                                self._idem_finish(idem_key, ok=False, error=str(exc)[:150])
                                answer = {"ok": False, "error": "handler: %s" % str(exc)[:150]}
                            else:
                                self._idem_finish(idem_key, ok=True, result=answer)
                    else:
                        try:
                            answer = entry[0](obj)
                        except Exception as exc:  # noqa: BLE001
                            answer = {"ok": False, "error": "handler: %s" % str(exc)[:150]}
                    if isinstance(answer, dict):
                        answer["trace_id"] = trace_id
            else:
                answer = {"id": obj.get("id"), "ok": False,
                          "error": {"code": 1001, "message": "needs apply:true",
                                    "data": cmd_name}}
            self.log("%s -> %s" % (cmd_name, json.dumps(answer, ensure_ascii=False)[:200]))
            self._answer(name, answer)
            try:
                os.remove(path)
            except OSError:
                pass
            processed += 1
        self._purge_stale_in()
        self._rotate_out()
        return processed


def okwrap(res):
    res = res if isinstance(res, dict) else {"result": res}
    return {"ok": "error" not in res, **res}


def h_status(cmd):
    return okwrap(bridge_client.call("status"))

def h_send(cmd):
    return okwrap(bridge_client.call("send", text=str(cmd.get("text") or "")))

def h_read(cmd):
    return okwrap(bridge_client.call("read"))

def h_pause(cmd):
    return okwrap(bridge_client.call("pause", reason=str(cmd.get("reason") or "api")))

def h_resume(cmd):
    return okwrap(bridge_client.call("resume", reason=str(cmd.get("reason") or "api")))

def h_report(cmd):
    return okwrap(bridge_client.call("report", limit=int(cmd.get("limit") or 20)))

def h_journal(cmd):
    return okwrap(bridge_client.call("journal", limit=int(cmd.get("limit") or 50)))

def h_config(cmd):
    return okwrap(bridge_client.call("config", changes=cmd.get("changes") or None))

def h_daemon(cmd):
    return okwrap(bridge_client.call("daemon", action=str(cmd.get("action") or "status")))

def h_tabs(cmd):
    return okwrap(bridge_client.call("tabs"))

def h_tab_select(cmd):
    return okwrap(bridge_client.call("tab_select", tab_id=str(cmd.get("tab_id") or "")))

def h_launch(cmd):
    return okwrap(bridge_client.call("launch", port=cmd.get("port"), profile_mode=cmd.get("profile_mode")))

def h_tab_open(cmd):
    return okwrap(bridge_client.call("tab_open", url=str(cmd.get("url") or "")))

def h_tab_list(cmd):
    return okwrap(bridge_client.call("tab_list"))

def h_tab_switch(cmd):
    return okwrap(bridge_client.call("tab_switch", tab_id=str(cmd.get("tab_id") or "")))

def h_navigate(cmd):
    return okwrap(bridge_client.call("navigate", url=str(cmd.get("url") or ""), tab_id=str(cmd.get("tab_id") or "")))

def h_send_file(cmd):
    return okwrap(bridge_client.call("send_file", path=str(cmd.get("path") or ""), text=str(cmd.get("text") or "")))

def h_send_files(cmd):
    raw = cmd.get("paths") or cmd.get("path") or []
    paths = [p.strip() for p in raw.split(";") if p.strip()] if isinstance(raw, str) else [str(p) for p in raw if str(p).strip()]
    return okwrap(bridge_client.call("send_files", paths=paths, text=str(cmd.get("text") or "")))

def h_send_attach_wait(cmd):
    raw = cmd.get("paths") or cmd.get("path") or []
    paths = [p.strip() for p in raw.split(";") if p.strip()] if isinstance(raw, str) else [str(p) for p in raw if str(p).strip()]
    return okwrap(bridge_client.call("send_attach_wait", paths=paths,
                                    text=str(cmd.get("text") or ""),
                                    timeout=float(cmd.get("timeout") or 60)))

def h_chip_remove(cmd):
    return okwrap(bridge_client.call("chip_remove", name=str(cmd.get("name") or "")))

def h_exec(cmd):
    return okwrap(bridge_client.call("exec", action=str(cmd.get("action") or ""),
                                  selector=str(cmd.get("selector") or ""),
                                  key=str(cmd.get("key") or ""),
                                  timeout_ms=int(cmd.get("timeout_ms") or 3000),
                                  intercept_chooser=bool(cmd.get("intercept_chooser")),
                                  limit=int(cmd.get("limit") or 20),
                                  duration_ms=int(cmd.get("duration_ms") or 5000),
                                  max_events=int(cmd.get("max_events") or 50)))

def h_policy(cmd):
    return okwrap(bridge_client.call("policy", capability=str(cmd.get("capability") or "")))

def h_ping(cmd):
    return {"ok": True, "cmd": "ping", "program": bridge_core.TOOL_ID}

def h_health(cmd):
    return okwrap(bridge_client.call("health"))


def build_api(base_dir=None):
    api = FileApi(base_dir)
    global API
    API = api
    api.register("status", h_status, read=True)
    api.register("read", h_read, read=True)
    api.register("report", h_report, read=True)
    api.register("journal", h_journal, read=True)
    api.register("send", h_send, read=False)
    api.register("pause", h_pause, read=False)
    api.register("resume", h_resume, read=False)
    api.register("config", h_config, read=False)
    api.register("daemon", h_daemon, read=False)
    api.register("tabs", h_tabs, read=True)
    api.register("tab_select", h_tab_select, read=False)
    api.register("launch", h_launch, read=False)
    api.register("tab_open", h_tab_open, read=False)
    api.register("tab_list", h_tab_list, read=True)
    api.register("tab_switch", h_tab_switch, read=False)
    api.register("navigate", h_navigate, read=False)
    api.register("send_file", h_send_file, read=False)
    api.register("send_files", h_send_files, read=False)
    api.register("send_attach_wait", h_send_attach_wait, read=False)
    api.register("chip_remove", h_chip_remove, read=False)
    api.register("exec", h_exec, read=False)
    api.register("policy", h_policy, read=True)
    api.register("ping", h_ping, read=True)
    api.register("health", h_health, read=True)
    api.register("schema", lambda cmd: {"commands": api.schema()}, read=True)
    return api


API = build_api()

if __name__ == "__main__":
    sys.stdout.buffer.write(("[bridge_api_adapter] сервер файлового API: %s (%d команд)\n"
                             % (API.in_dir, len(API.commands))).encode("utf-8"))
    try:
        while True:
            API.poll_once()
            time.sleep(API.poll)
    except KeyboardInterrupt:
        pass
