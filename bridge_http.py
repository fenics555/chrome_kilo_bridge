# -*- coding: utf-8 -*-
r"""HTTP-мост chrome_kilo_bridge: 127.0.0.1:11520 (ThreadingHTTPServer).
Все эндпоинты -> bridge_core.run; /api/tabs -> движок (транспорт chrome), без Chrome —
"CDP unavailable", не падать; GET / -> ui/index.html, GET /app.js -> ui/app.js; CORS.
E5: /api/config (только через bridge_core.save_config), /api/chrome/launch,
/api/tabs/select, /api/daemon/start|stop|status (сушит E4-логику bridge_daemon.tick,
в dry-run — симуляция тиков). Логика не дублируется.
Запуск: python -X utf8 bridge_http.py [port]
"""
import hashlib
import json
import sys
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import bridge_core

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import kilo_bridge  # noqa: F401
    import cdp_chrome
except Exception:  # noqa: BLE001
    cdp_chrome = None
try:
    import bridge_daemon
except Exception:  # noqa: BLE001
    bridge_daemon = None
try:
    import ext_transport
except Exception:  # noqa: BLE001
    ext_transport = None
try:
    import bridge_api_adapter
except Exception:  # noqa: BLE001
    bridge_api_adapter = None

UI_PATH = bridge_core.ROOT / "ui" / "index.html"
UI_JS_PATH = bridge_core.ROOT / "ui" / "app.js"
PLACEHOLDER = ('<!doctype html><html lang="ru"><head><meta charset="utf-8">'
               '<title>chrome_kilo_bridge — пульт (E5)</title></head>'
               '<body><h1>МОСТ CHROME↔KILO</h1><p>placeholder E5 — UI заполнит E5.</p></body></html>')

# #3/#4 (server-side): ext_build = детерминированный SHA-256 содержимого extension/* (не mtime).
EXT_BUILD = None
EXT_BUILD_TS = ""


def compute_ext_build():
    global EXT_BUILD, EXT_BUILD_TS
    folder = bridge_core.ROOT / "extension"
    h = hashlib.sha256()
    try:
        for f in sorted(folder.iterdir()):
            if f.is_file():
                h.update(f.read_bytes())
    except Exception as exc:  # noqa: BLE001
        bridge_core.soft_log("error", f"ext_build: {exc}")
        return EXT_BUILD or ""
    val = h.hexdigest()[:12]
    if val != EXT_BUILD:
        bridge_core.soft_log("ext_build", f"ext_build={val[:12]} prev={(EXT_BUILD or '-')[:12]}")
        EXT_BUILD = val
        EXT_BUILD_TS = bridge_core.utcnow()
    return val


EXT_BUILD = compute_ext_build()

POST_ROUTES = {"send": "send", "read": "read", "send_file": "send_file", "send_files": "send_files", "pause": "pause", "resume": "resume",
               "report": "report", "journal": "journal", "status": "status",
               "config": "config", "daemon": "daemon", "tabs": "tabs",
                "tabs/select": "tab_select", "tabs/open": "tab_open",
                "tabs/list": "tab_list", "tabs/switch": "tab_switch",
                "navigate": "navigate",
                "chrome/launch": "launch",
                "ext/result": "ext_result",
                "chip/remove": "chip_remove",
                 "exec": "exec",
                  "daemon/start": "daemon", "daemon/stop": "daemon",
                   "send_attach_wait": "send_attach_wait",
                    "schema": "schema", "ping": "ping",
                    "ext_version": "ext_version",
                     "version": "version", "build_info": "build_info",
                     "probe": "probe"}


def build_kwargs(cmd, seg, body):
    kw = {}
    if cmd == "config":
        kw["changes"] = body
    elif cmd == "daemon":
        kw["action"] = {"daemon/start": "start", "daemon/stop": "stop"}.get(seg, str(body.get("action") or "status"))
        if body.get("dry_run") is not None:
            kw["dry_run"] = bool(body["dry_run"])
        if body.get("interval"):
            kw["interval"] = int(body["interval"])
    elif cmd == "tab_select":
        kw["tab_id"] = str(body.get("tab_id") or "")
    elif cmd == "launch":
        kw["port"] = body.get("port")
        kw["profile_mode"] = body.get("profile_mode")
    elif cmd == "tab_open":
        kw["url"] = str(body.get("url") or "")
    elif cmd == "tab_switch":
        kw["tab_id"] = str(body.get("tab_id") or "")
    elif cmd == "navigate":
        kw["url"] = str(body.get("url") or "")
        kw["tab_id"] = str(body.get("tab_id") or "")
    elif cmd == "send":
        kw["text"] = str(body.get("text") or "")
    elif cmd == "send_file":
        kw["path"] = str(body.get("path") or "")
    elif cmd == "send_files":
        raw = body.get("paths") or body.get("path") or []
        if isinstance(raw, str):
            kw["paths"] = [p.strip() for p in raw.split(";") if p.strip()]
        else:
            kw["paths"] = [str(p) for p in raw if str(p).strip()]
        kw["text"] = str(body.get("text") or "")
    elif cmd == "send_attach_wait":
        raw = body.get("paths") or body.get("path") or []
        if isinstance(raw, str):
            kw["paths"] = [p.strip() for p in raw.split(";") if p.strip()]
        else:
            kw["paths"] = [str(p) for p in raw if str(p).strip()]
        kw["text"] = str(body.get("text") or "")
        if body.get("timeout"):
            kw["timeout"] = float(body["timeout"])
    elif cmd == "ext_result":
        kw["task_id"] = str(body.get("task_id") or "")
        kw["status"] = str(body.get("status") or "")
        kw["payload"] = body.get("payload")
    elif cmd == "chip_remove":
        kw["name"] = str(body.get("name") or "")
    elif cmd == "exec":
        kw["action"] = str(body.get("action") or "")
        kw["selector"] = str(body.get("selector") or "")
        kw["key"] = str(body.get("key") or "")
        kw["timeout_ms"] = int(body.get("timeout_ms") or 3000)
        kw["intercept_chooser"] = bool(body.get("intercept_chooser"))
        kw["limit"] = int(body.get("limit") or 20)
        kw["duration_ms"] = int(body.get("duration_ms") or 5000)
        kw["max_events"] = int(body.get("max_events") or 50)
    elif cmd in ("pause", "resume"):
        kw["reason"] = str(body.get("reason") or "")
    elif cmd in ("report", "journal"):
        kw["limit"] = int(body.get("limit") or 20)
    return kw


def api_tabs():
    return safe_run("tabs")


def probe_read(body):
    # POST /api/probe: существующий read-дизпетч (bridge_core.run("read") -> ext read_stabilized/
    # enqueue) по выбранной вкладке, без файла api\in, без apply:true. Вариант sync: read-путь
    # блокирующий (ждёт Event до submit_result), поэтому chat_state_ts здесь уже свежий —
    # записан record_chat_state в submit_result. Новый транспорт не изобретается.
    tab = str(body.get("tab_id") or "") or str(bridge_core.get_state().get("selected_tab") or "")
    res = safe_run("read", tab=tab)
    st = bridge_core.get_state()
    out = {"ok": "error" not in res,
           "chat_state": st.get("chat_state"),
           "chat_state_ts": st.get("chat_state_ts")}
    if res.get("task_id"):
        out["task_id"] = res["task_id"]
    if res.get("error"):
        out["error"] = res["error"]
    return out


SERVICE_HANDLES = {"schema", "ping"}


def service_run(cmd, body):
    if bridge_api_adapter is None:
        return {"error": "api adapter not registered", "cmd": cmd}
    entry = bridge_api_adapter.API.commands.get(cmd)
    if entry is None:
        return {"error": f"unknown command: {cmd}", "cmd": cmd}
    try:
        res = entry[0](body if isinstance(body, dict) else {})
    except Exception as exc:  # noqa: BLE001
        bridge_core.soft_log("error", f"{cmd}: {exc}")
        return {"error": f"internal: {exc}", "cmd": cmd}
    return res if isinstance(res, dict) else {"result": res}


def safe_run(cmd, **kw):
    try:
        res = bridge_core.run(cmd, **kw)
    except Exception as exc:  # noqa: BLE001
        bridge_core.soft_log("error", f"{cmd}: {exc}")
        return {"error": f"internal: {exc}", "cmd": cmd}
    return res if isinstance(res, dict) else {"result": res}


class Handler(BaseHTTPRequestHandler):
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _reply(self, body, code=200, ctype="application/json; charset=utf-8", headers=None):
        raw = body.encode("utf-8")
        self.send_response(code)
        self._cors()
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _json(self, obj, code=200, headers=None):
        self._reply(json.dumps(obj, ensure_ascii=False), code, headers=headers)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _res(self, res, key="result"):
        self._json({"ok": "error" not in res, key: res})

    def do_GET(self):
        try:
            self._handle_get()
        except Exception as exc:  # noqa: BLE001
            bridge_core.soft_log("error", f"GET {self.path}: {exc}")
            self._json({"ok": False, "error": f"internal: {exc}"}, 500)

    def _handle_get(self):
        u = urlparse(self.path)
        path = u.path.rstrip("/") or "/"
        q = parse_qs(u.query)
        if path == "/favicon.ico":
            self.send_response(204)
            self._cors()
            self.end_headers()
        elif path == "/api/status":
            self._res(safe_run("status"), "status")
        elif path == "/api/read":
            self._res(safe_run("read"))
        elif path == "/api/report":
            self._res(safe_run("report", limit=int((q.get("limit") or [20])[0])))
        elif path == "/api/journal":
            self._res(safe_run("journal", limit=int((q.get("limit") or [50])[0])))
        elif path == "/api/config":
            self._res(safe_run("config"))
        elif path == "/api/policy":
            self._res(safe_run("policy"))
        elif path == "/api/daemon":
            self._res(safe_run("daemon", action="status"))
        elif path == "/api/tabs":
            self._res(api_tabs())
        elif path == "/api/heartbeat":
            # §10 2.2.0 (телеметрия А): heartbeat расширения (30 с), GET без тела; ext_heartbeat с trace_id
            hb = (q.get('trace_id') or [''])[0] or bridge_core.gen_trace_id("heartbeat")
            bridge_core.soft_log("ext_heartbeat", f"client={(q.get('client_id') or [''])[0]} tab={(q.get('tab_id') or [''])[0]}", trace_id=hb)
            self._json({"ok": True, "event": "ext_heartbeat", "trace_id": hb})
        elif path == "/api/ext_version":
            self._json({"ext_build": compute_ext_build(), "ts": EXT_BUILD_TS or bridge_core.utcnow()})
        elif path == "/api/version":  # Fix 3 GET-alias: тот же payload, что POST
            self._res(safe_run("version"))
        elif path == "/api/ext/poll":
            if ext_transport is None:
                self._json({"ok": False, "error": "ext transport not registered"}, 503)
            else:
                task = ext_transport.poll((q.get("client_id") or [""])[0], (q.get("tab_id") or [""])[0],
                                          int((q.get("wait") or [20])[0]), (q.get("op") or [None])[0],
                                          (q.get("url") or [""])[0], self.headers.get("X-Ext-Version"))
                eb = compute_ext_build()
                hdr = {"X-Ext-Build": eb}
                if task is None:
                    self.send_response(204)
                    self._cors()
                    self.send_header("X-Ext-Build", eb)
                    if str(bridge_core.get_state().get("chat_state") or "") == "quota_exceeded":
                        self.send_header("X-KB-Backoff", "60")
                    self.end_headers()
                elif isinstance(task, dict) and "error" in task:
                    code = 409 if task["error"] == "STALE_TASK" else 400
                    self._json({"ok": False, "error": task["error"], "ext_build": eb}, code, headers=hdr)
                else:
                    self._json({"ok": True, "task": task,
                                "target_domain": bridge_core.target_domain(), "ext_build": eb},
                               headers=hdr)
        elif path in ("/app.js", "/ui/app.js"):
            if UI_JS_PATH.exists():
                self._reply(UI_JS_PATH.read_text(encoding="utf-8"), ctype="application/javascript; charset=utf-8")
            else:
                self._json({"ok": False, "error": "ui/app.js не найден"}, 404)
        elif path in ("/", "/index.html"):
            if UI_PATH.exists():
                self._reply(UI_PATH.read_text(encoding="utf-8"), ctype="text/html; charset=utf-8")
            else:
                self._reply(PLACEHOLDER, ctype="text/html; charset=utf-8")
        else:
            self._json({"ok": False, "error": f"unknown endpoint: {path}"}, 404)

    def do_POST(self):
        try:
            self._handle_post()
        except Exception as exc:  # noqa: BLE001
            bridge_core.soft_log("error", f"POST {self.path}: {exc}")
            self._json({"ok": False, "error": f"internal: {exc}"}, 500)

    def _handle_post(self):
        path = urlparse(self.path).path.rstrip("/")
        seg = path[len("/api/"):] if path.startswith("/api/") else ""
        cmd = POST_ROUTES.get(seg)
        if cmd == "ext_version":
            self._json({"ext_build": compute_ext_build(), "ts": EXT_BUILD_TS or bridge_core.utcnow()})
            return
        if cmd not in bridge_core.COMMANDS and cmd not in SERVICE_HANDLES and cmd != "probe":
            self._json({"ok": False, "error": f"unknown endpoint: {path}",
                        "commands": sorted(bridge_core.COMMANDS)}, 404)
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n).decode("utf-8") if n else ""
            body = json.loads(raw) if raw else {}
        except ValueError:
            self._json({"ok": False, "error": 'нужен JSON body {"text":...}'}, 400)
            return
        if not isinstance(body, dict):
            self._json({"ok": False, "error": "нужен JSON объект (не массив/строка)"}, 400)
            return
        if cmd == "send" and not str(body.get("text") or "").strip():
            self._json({"ok": False, "error": 'нужен JSON body {"text":...}'}, 400)
            return
        if cmd == "send_files" and not (body.get("paths") or body.get("path")):
            self._json({"ok": False, "error": 'нужен JSON body {"paths":[...]}'}, 400)
            return
        if cmd == "probe":
            self._json(probe_read(body))
            return
        if cmd in SERVICE_HANDLES:
            self._res(service_run(cmd, body))
            return
        kw = build_kwargs(cmd, seg, body)
        self._res(safe_run(cmd, **kw))

    def log_message(self, fmt, *args):
        bridge_core.soft_log("http", (fmt % args)[:200])


def make_server(port=None):
    p = int(port or bridge_core.load_config().get("ui_port", 11520))
    srv = ThreadingHTTPServer(("127.0.0.1", p), Handler)
    srv.daemon_threads = True
    return srv


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    port = int(argv[0]) if argv else None
    srv = make_server(port)
    sys.stdout.buffer.write(f"[http] сервер на http://127.0.0.1:{srv.server_port}\n".encode("utf-8"))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
