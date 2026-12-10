# -*- coding: utf-8 -*-
r"""Сторож цикла chrome_kilo_bridge (E4).
Односторонние очереди: Kilo→Chrome и Chrome→Kilo поверх ОДНОГО движка (bridge_core.run
для команд; транспорты — только через реестр движка register_transport).
Интервал 20 с; debounce — не чаще max_exchanges_per_min; таймаут 10 с;
анти-петля §4.7: тот же хеш или тот же провал дважды = стоп + пауза с записью loop-guard;
пауза при явном вопросе (detect_question) и при окне >= pause_pct.
--dry-run по умолчанию (по умолчанию и есть режим): реальный Chrome и живые окна НЕ трогаем,
только симуляция с записью в журнал. --live — реальные транспорты.
Выход по SIGINT/SIGTERM — корректный, с записью daemon-exit.
Запуск: python -X utf8 bridge_daemon.py [--interval N] [--live] [--json]
"""
import json
import os
import signal
import sys
import threading
import time
from collections import deque
from pathlib import Path

import bridge_core

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import kilo_bridge  # noqa: F401  транспорт 'kilo'
    import cdp_chrome  # noqa: F401  транспорт 'chrome'
except Exception:  # noqa: BLE001
    pass

INTERVAL = 20
STOP = False
ECHO_SKIPS = 0


class LoopGuard:
    """Счётчик повторов §4.7: тот же хеш (или тот же провал) дважды = guard."""

    def __init__(self):
        self.seen = {}
        self.fail = {}

    def text(self, t):
        h = bridge_core.sha(t)
        self.seen[h] = self.seen.get(h, 0) + 1
        if self.seen[h] >= 2:
            return {"action": "guard", "why": "same-hash-twice", "hash": h}
        if bridge_core.is_echo(t):
            return {"action": "skip", "why": "echo", "hash": h}
        return {"action": "pass", "hash": h}

    def failure(self, err):
        self.fail[err] = self.fail.get(err, 0) + 1
        if self.fail[err] >= 2:
            return {"action": "guard", "why": "same-failure-twice", "error": err}
        return {"action": "pass", "error": err}


def tcall(name, cmd, **kw):
    fn = bridge_core._TRANSPORTS.get(name)
    if fn is None:
        return {"error": f"transport not registered: {name}"}
    try:
        return fn(cmd, timeout=10, **kw)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{name}: {str(exc)[:150]}"}


def _sig(signum, frame):
    global STOP
    STOP = True


def tick(guard, meter, dry, tick_no=0):
    cfg = bridge_core.load_config()
    st = bridge_core.get_state()
    if st.get("paused"):
        return {"tick": "skip", "why": "paused", "reason": st.get("pause_reason", "")}
    pct = bridge_core.window_pct()
    if pct is not None and pct >= int(cfg.get("pause_pct", 85)):
        bridge_core.set_paused(True, f"window {pct}% >= {cfg.get('pause_pct')}%")
        return {"tick": "pause", "why": "window", "pct": pct}
    max_ex = int(cfg.get("max_exchanges_per_min", 12))
    now = time.time()
    while meter and now - meter[0] > 60:
        meter.popleft()
    sent = 0
    for queue, reader, sender in (("kilo->chrome", "kilo", "chrome"),
                                  ("chrome->kilo", "chrome", "kilo")):
        if dry:
            text = f"dry-run sim {queue} #{tick_no}"
        else:
            r = tcall(reader, "read")
            if r.get("error"):
                g = guard.failure(f"{queue}|{r['error']}")
                if g["action"] == "guard":
                    bridge_core.set_paused(True, "loop-guard")
                    bridge_core.journal_append({"event": "loop-guard", "queue": queue,
                                                "why": g["why"], "error": g["error"]})
                    return {"tick": "guard", "queue": queue, "why": g["why"]}
                return {"tick": "error", "queue": queue, "error": r["error"]}
            text = str(r.get("text", ""))
        if not text:
            continue
        if bridge_core.detect_question(text):
            bridge_core.set_paused(True, f"question in {queue}")
            return {"tick": "pause", "why": "question", "queue": queue}
        g = guard.text(text)
        if g["action"] == "guard":
            bridge_core.set_paused(True, "loop-guard")
            bridge_core.journal_append({"event": "loop-guard", "queue": queue,
                                        "why": g["why"], "hash": g["hash"]})
            return {"tick": "guard", "queue": queue, "why": g["why"], "hash": g["hash"]}
        if g["action"] == "skip":
            bridge_core.journal_append({"event": "skip", "queue": queue,
                                        "why": "echo", "hash": g["hash"]})
            continue
        if len(meter) >= max_ex:
            bridge_core.journal_append({"event": "debounce", "queue": queue, "hash": g["hash"]})
            continue
        meter.append(now)
        sent += 1
        bridge_core.journal_append({"event": "exchange", "queue": queue, "hash": g["hash"],
                                    "text_len": len(text), "dry_run": dry})
    return {"tick": "ok", "sent": sent, "window_pct": pct}


RUNNER = {"thread": None, "stop": threading.Event(), "dry_run": True, "interval": INTERVAL,
          "ticks": 0, "last": None, "started_at": None, "stopped_at": None}


def _runner_loop(guard, meter, dry, interval):
    n = 0
    while not RUNNER["stop"].is_set():
        n += 1
        RUNNER["ticks"] = n
        try:
            res = tick(guard, meter, dry, n)
        except Exception as exc:  # noqa: BLE001
            res = {"tick": "error", "error": str(exc)[:150]}
        RUNNER["last"] = res
        if res.get("tick") == "guard":
            break
        RUNNER["stop"].wait(interval)


def daemon_impl(action, dry_run=None, interval=None, **kw):
    cfg = bridge_core.load_config()
    act = str(action or "status")
    running = RUNNER["thread"] is not None and RUNNER["thread"].is_alive()
    if act == "status":
        return {"cmd": "daemon", "running": running, "dry_run": RUNNER["dry_run"],
                "interval": RUNNER["interval"], "ticks": RUNNER["ticks"], "last": RUNNER["last"],
                "started_at": RUNNER["started_at"], "stopped_at": RUNNER["stopped_at"]}
    if act == "start":
        if running:
            return {"cmd": "daemon", "status": "already_running", "ticks": RUNNER["ticks"]}
        dry = bool(cfg.get("dry_run", True)) if dry_run is None else bool(dry_run)
        iv = int(interval or cfg.get("daemon_interval", INTERVAL))
        RUNNER.update({"dry_run": dry, "interval": iv, "stop": threading.Event(),
                       "ticks": 0, "last": None, "started_at": bridge_core.utcnow()})
        thread = threading.Thread(target=_runner_loop, args=(LoopGuard(), deque(), dry, iv), daemon=True)
        RUNNER["thread"] = thread
        thread.start()
        bridge_core.journal_append({"event": "daemon-start", "dry_run": dry, "interval": iv})
        return {"cmd": "daemon", "status": "started", "dry_run": dry, "interval": iv}
    if act == "stop":
        thread = RUNNER["thread"]
        if thread is None or not thread.is_alive():
            return {"cmd": "daemon", "status": "not_running", "ticks": RUNNER["ticks"]}
        RUNNER["stop"].set()
        thread.join(timeout=max(2.0, float(RUNNER["interval"]) + 2.0))
        RUNNER["stopped_at"] = bridge_core.utcnow()
        bridge_core.journal_append({"event": "daemon-stop", "ticks": RUNNER["ticks"]})
        return {"cmd": "daemon", "status": "stopped", "ticks": RUNNER["ticks"],
                "running": thread.is_alive()}
    return {"cmd": "daemon", "error": f"unknown action: {act}", "actions": ["status", "start", "stop"]}


bridge_core.register_daemon(daemon_impl)


def emit(obj):
    sys.stdout.buffer.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    dry = "--live" not in argv
    interval = INTERVAL
    if "--interval" in argv:
        i = argv.index("--interval")
        if i + 1 < len(argv):
            interval = max(1, int(argv[i + 1]))
    signal.signal(signal.SIGINT, _sig)
    try:
        signal.signal(signal.SIGTERM, _sig)
    except (OSError, ValueError):  # noqa: BLE001
        pass
    guard, meter = LoopGuard(), deque()
    bridge_core.soft_log("daemon-start", f"dry_run={dry} interval={interval} pid={os.getpid()}")
    emit({"daemon": "start", "dry_run": dry, "interval": interval, "pid": os.getpid()})
    n = 0
    while not STOP:
        n += 1
        res = tick(guard, meter, dry, n)
        emit(res)
        if res.get("tick") == "guard":
            break
        left = interval
        while left > 0 and not STOP:
            time.sleep(1)
            left -= 1
    bridge_core.journal_append({"event": "daemon-exit",
                                "reason": "signal-stop" if STOP else "guard-stop"})
    emit({"daemon": "exit", "reason": "signal-stop" if STOP else "guard-stop"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
