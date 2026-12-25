# chrome_kilo_bridge — E3: ro-читатель kilo.db + передача промпта в окно Kilo Code (Win32, dry-run).
# Чистый stdlib. pywinauto/uiautomation НЕ использовать. БД — только mode=ro.
import ctypes
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import bridge_core

FOOTER_RE = re.compile(r"\[НОГА:[^\]]*\]")

KILO_DEFAULTS = {
    "target_session": None,
    "kilo_window_class": None,
    "kilo_window_title": "Kilo Code",
    "dry_run": True,
    "enter_delay_ms": 200,
    "paste_delay_ms": 120,
}


def cfg_get(cfg, key):
    return cfg.get(key, KILO_DEFAULTS.get(key))


def connect_ro(config=None, db_path=None):
    cfg = config or bridge_core.load_config()
    db = db_path or cfg.get("kilo_db")
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


def target_session(conn, config=None):
    cfg = config or bridge_core.load_config()
    ts = cfg_get(cfg, "target_session")
    if ts:
        row = conn.execute("SELECT id FROM session WHERE id=?", (ts,)).fetchone()
        if row:
            return row[0]
    # 10.12.2026 (консилиум 25 раундов, слово владельца): селектор «последняя писавшая сессия»
    # (ORDER BY time_updated/time_created DESC) запрещён (.clinerules §1.7).
    # bridge_session.json — только кэш ПОДТВЖДЁННОГО sid; нет подтверждённого sid -> None, не угадывать.
    p = bridge_core.ROOT / "bridge_session.json"
    if p.exists():
        try:
            cached = json.loads(p.read_text(encoding="utf-8")).get("session_id")
            if cached and conn.execute("SELECT id FROM session WHERE id=?", (cached,)).fetchone():
                return cached
        except Exception as exc:
            bridge_core.soft_log("error", "target_session cache read fail: %s" % str(exc)[:150])
    return None


def read_step_finish(conn, config=None, update_state=True):
    cfg = config or bridge_core.load_config()
    sid = target_session(conn, cfg)
    if not sid:
        return {"error": "no root session", "session_id": None}
    row = conn.execute(
        "SELECT data FROM part WHERE session_id=? AND json_extract(data,'$.type')='step-finish' ORDER BY time_created DESC LIMIT 1",
        (sid,),
    ).fetchone()
    if not row:
        return {"error": "no step-finish row", "session_id": sid, "time": None, "tokens": None, "pct": None}
    d = json.loads(row[0])
    t = d.get("time") or {}
    end = int(t.get("end") or t.get("start") or 0)
    tokens = d.get("tokens") or {}
    used = int(tokens.get("input", 0)) + int((tokens.get("cache") or {}).get("read", 0))
    limit = int(cfg.get("window_limit", 262144))
    pct = round(used * 100.0 / limit, 1) if limit else None
    st = bridge_core.get_state()
    seen = st.get("last_seen_step_finish")
    seen_num = None
    try:
        seen_num = int(seen)
    except (TypeError, ValueError):
        pass
    is_new = seen_num is None or end > seen_num
    if is_new and update_state:
        st["last_seen_step_finish"] = end
        bridge_core.save_state(st)
    return {
        "session_id": sid,
        "time": end,
        "snapshot": d.get("snapshot"),
        "tokens": tokens,
        "used": used,
        "pct": pct,
        "new": is_new,
    }


def extract_final_report(conn, session_id=None, config=None):
    cfg = config or bridge_core.load_config()
    sid = session_id or target_session(conn, cfg)
    if not sid:
        return {"error": "no session", "text": "", "footer": ""}
    msg = conn.execute(
        "SELECT id FROM message WHERE session_id=? AND json_extract(data,'$.role')='assistant' ORDER BY time_created DESC LIMIT 1",
        (sid,),
    ).fetchone()
    if not msg:
        return {"error": "no assistant message", "session_id": sid, "text": "", "footer": ""}
    rows = conn.execute(
        "SELECT data FROM part WHERE message_id=? AND json_extract(data,'$.type')='text' ORDER BY time_created",
        (msg[0],),
    ).fetchall()
    text = "\n".join(json.loads(r[0]).get("text", "") for r in rows)
    m = FOOTER_RE.search(text)
    return {"session_id": sid, "message_id": msg[0], "text": text, "footer": m.group(0) if m else ""}


# --- Win32: путь буфера = Set-Clipboard через PowerShell (UTF-16 корректно, без OpenClipboard),
# вставка = SendInput VK_CONTROL+'V' (ctypes), Enter после задержки и повторной проверки фокуса. ---

ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
VK_RETURN = 0x0D
VK_V = 0x56


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32),
                ("dwExtraInfo", ULONG_PTR)]


class INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT)]
    _fields_ = [("type", ctypes.c_uint32), ("u", _U)]


def _key(vk, release=False):
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki.wVk = vk
    inp.u.ki.dwFlags = KEYEVENTF_KEYUP if release else 0
    return inp


def _send_input(inp):
    return ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))


def find_window(cfg):
    if os.name != "nt":
        return None
    return ctypes.windll.user32.FindWindowW(cfg_get(cfg, "kilo_window_class"), cfg_get(cfg, "kilo_window_title"))


def has_focus(hwnd):
    if os.name != "nt":
        return False
    return ctypes.windll.user32.GetForegroundWindow() == hwnd


def copy_clipboard(text):
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", "$input | Set-Clipboard"],
        input=text, capture_output=True, text=True, encoding="utf-8",
    )
    return proc.returncode == 0


def transfer(text, config=None, dry_run=None, conn=None, session_id=None):
    cfg = config or bridge_core.load_config()
    st = bridge_core.get_state()
    h = bridge_core.sha(text)
    if bridge_core.is_echo(text):
        bridge_core.journal_append({"event": "echo_skipped", "hash": h, "text_len": len(text)})
        return {"error": "echo-guard: [BRIDGE:] текст не пересылается", "hash": h}
    if any(e.get("event") == "sent" and e.get("hash") == h for e in bridge_core.journal_read(1000)):
        return {"error": "duplicate: хеш уже отправлен", "hash": h}
    if st.get("paused"):
        return {"error": "PAUSED", "reason": st.get("pause_reason")}
    if conn is not None:
        sf = read_step_finish(conn, cfg, update_state=False)
        pct = sf.get("pct")
    else:
        pct = bridge_core.window_pct()
    pause_pct = int(cfg.get("pause_pct", 85))
    if (pct is not None and pct >= pause_pct) or bridge_core.detect_question(text):
        reason = f"window {pct}% >= {pause_pct}%" if pct is not None and pct >= pause_pct else "вопрос в тексте"
        bridge_core.set_paused(True, reason)
        bridge_core.journal_append({"event": "blocked", "hash": h, "reason": reason, "text_len": len(text)})
        return {"error": "auto-pause: вслепую не отправляем", "reason": reason, "hash": h}
    if dry_run is None:
        dry_run = bool(cfg_get(cfg, "dry_run"))
    if dry_run:
        plan = {
            "dry_run": True,
            "hash": h,
            "clipboard": "Set-Clipboard через PowerShell (UTF-16)",
            "paste": "SendInput VK_CONTROL+'V'",
            "enter": f"SendInput VK_RETURN после {int(cfg_get(cfg, 'enter_delay_ms'))} мс",
            "focus_check": "GetForegroundWindow()==hwnd перед Enter",
            "window_title": cfg_get(cfg, "kilo_window_title"),
            "text_len": len(text),
        }
        bridge_core.journal_append({"event": "plan", "hash": h, "text_len": len(text), "dry_run": True})
        return plan
    hwnd = find_window(cfg)
    if not hwnd:
        bridge_core.journal_append({"event": "focus-loss", "hash": h, "reason": f"окно не найдено: {cfg_get(cfg, 'kilo_window_title')}"})
        return {"error": "FOCUS-LOSS: окно Kilo Code не найдено", "hash": h}
    ctypes.windll.user32.SetForegroundWindow(hwnd)
    time.sleep(max(0.05, int(cfg_get(cfg, "paste_delay_ms")) / 1000.0))
    if not has_focus(hwnd):
        bridge_core.journal_append({"event": "focus-loss", "hash": h, "reason": "фокус потерян до вставки"})
        return {"error": "FOCUS-LOSS: фокус потерян до вставки", "hash": h}
    if not copy_clipboard(text):
        return {"error": "clipboard: Set-Clipboard не удалось", "hash": h}
    _send_input(_key(VK_CONTROL, release=False))
    _send_input(_key(VK_V, release=False))
    _send_input(_key(VK_V, release=True))
    _send_input(_key(VK_CONTROL, release=True))
    time.sleep(max(0.05, int(cfg_get(cfg, "enter_delay_ms")) / 1000.0))
    if not has_focus(hwnd):
        bridge_core.journal_append({"event": "focus-loss", "hash": h, "reason": "фокус потерян перед Enter — не отправлено"})
        return {"error": "FOCUS-LOSS: фокус потерян перед Enter", "hash": h}
    _send_input(_key(VK_RETURN, release=False))
    _send_input(_key(VK_RETURN, release=True))
    bridge_core.journal_append({"event": "sent", "hash": h, "text_len": len(text), "transport": "kilo"})
    st = bridge_core.get_state()
    st["last_sent_hash"] = h
    bridge_core.save_state(st)
    return {"sent": True, "hash": h, "hwnd": hwnd, "transport": "kilo"}


def kilo_transport(cmd, **kw):
    cfg = bridge_core.load_config()
    dry = kw.get("dry_run")
    conn = kw.get("conn") or connect_ro(cfg)
    close = kw.get("conn") is None
    try:
        if cmd == "send":
            return transfer(str(kw.get("text", "")), config=cfg, dry_run=dry, conn=conn, session_id=kw.get("session_id"))
        if cmd == "read":
            return extract_final_report(conn, kw.get("session_id"), cfg)
        if cmd == "check":
            sf = read_step_finish(conn, cfg)
            rep = extract_final_report(conn, sf.get("session_id"), cfg)
            return {"cmd": "check", "step_finish": sf, "report": {"message_id": rep.get("message_id"), "footer": rep.get("footer"), "text_len": len(rep.get("text", ""))}}
        return {"error": f"kilo transport: unknown cmd: {cmd}", "commands": ["send", "read", "check"]}
    finally:
        if close:
            conn.close()


bridge_core.register_transport("kilo", kilo_transport)
bridge_core.register_transport("send", lambda **kw: kilo_transport("send", **kw))
bridge_core.register_transport("read", lambda **kw: kilo_transport("read", **kw))


def emit(obj):
    sys.stdout.buffer.write(json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    dry_run = "--dry-run" in argv
    args = [a for a in argv if a not in ("--json", "--dry-run")]
    cmd = args[0] if args else "check"
    kw = {}
    if "--text" in args:
        i = args.index("--text")
        kw["text"] = " ".join(args[i + 1:])
    if dry_run:
        kw["dry_run"] = True
    if cmd in ("send", "read"):
        res = bridge_core.run(cmd, **kw)
    elif cmd == "check":
        res = kilo_transport("check", **kw)
    else:
        res = bridge_core.run(cmd, **kw)
    bridge_core.soft_log(cmd, json.dumps(res, ensure_ascii=False)[:200])
    emit(res)
    return 0 if "error" not in res else 1


if __name__ == "__main__":
    raise SystemExit(main())
