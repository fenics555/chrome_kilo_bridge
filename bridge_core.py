# chrome_kilo_bridge — ЯДРО моста (Закон №7), V1. Никакой логики мостов: только движок + плагины E2/E3.
import hashlib, json, os, re, sqlite3, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

VERSION = "V1"
TOOL_ID = "chrome_kilo_bridge"
ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
STATE_PATH = ROOT / "state.json"
JOURNAL_PATH = ROOT / "journal" / "sent.jsonl"
LOG_PATH = ROOT / "logs" / "bridge.jsonl"
POLICY_PATH = ROOT / "policy.yaml"
OWNER_TOKEN_PATH = ROOT / "owner_token.txt"
OWNER_TOKEN_ENV = "BRIDGE_OWNER_TOKEN"
HOME_LOG_DIR = r"D:\AI\tools\agent"

ATTACH_TEXT_SPLIT_BYTES = 50 * 1024
ATTACH_MAX_FILE_BYTES = 50 * 1024 * 1024
ATTACH_MAX_FILES = 20

DEFAULT_CONFIG = {
    "cdp_port": 9222,
    "profile_mode": "main",
    "transport_mode": "ws",
    "main_profile": "C:\\Users\\User\\AppData\\Local\\Google\\Chrome\\User Data",
    "ui_port": 11520,
    "tab_filter": "udm=50|deepseek|qwen|giga.chat|alice.yandex.ru|kimi.com|longcat.ai",
    "window_limit": 262144,
    "pause_pct": 85,
    "max_exchanges_per_min": 12,
    "max_concurrent_polls": 12,
    "chrome_profile": "D:\\AI\\tools\\chrome_kilo_bridge\\chrome_profile",
    "kilo_db": "C:\\Users\\User\\.local\\share\\kilo\\kilo.db",
    "dry_run": True,
    "daemon_interval": 20,
    "start_url": "https://www.google.com/search?udm=50&aep=11",
    "attach_md_workaround": False,
    "attach_max_file_bytes": ATTACH_MAX_FILE_BYTES,
    "attach_max_files": ATTACH_MAX_FILES,
    "attach_text_split_bytes": ATTACH_TEXT_SPLIT_BYTES,
    "dom_selectors": [
        ".uMrZF",
        '[class*="MessageItem-styled__AssistantContent"]',
        ".MarkdownText",
        ".v-chat-assistant-message",
        ".MessageBubble-Container_type_text:not(.MessageBubble-Container_from-user)",
        ".ds-assistant-message-main-content",
        ".ds-markdown",
        ".response-message-content",
        ".custom-qwen-markdown",
        '[data-test-id="response-message"]',
        '[data-test-id="markdown"]',
        ".model-response-text",
        ".model-response",
        ".response-container-content",
        ".message-content",
        ".markdown-content",
    ],
    "input_selectors": [
        "textarea.ITIRGe",
        "textarea._27c9245",
        "textarea.message-input-textarea",
        'textarea[placeholder*="Спросите ГигаЧат"]',
        'textarea[placeholder*="Спросите"]',
        'div.chat-input-editor[contenteditable="true"]',
        '.chat-input [contenteditable="true"]',
        'div.ql-editor[contenteditable="true"]',
        "textarea",
        '[contenteditable="true"]',
    ],
}
DEFAULT_POLICY = {
    "deny_capabilities": [
        "write:.clinerules",
        "write:Z:\\*",
        "delete:any_without_trash",
        "git:rewrite_history",
        "bypass:stage7_acceptance",
        "modify:bridge_policy",
    ],
    "require_owner_token": True,
}
DEFAULT_STATE = {
    "paused": False,
    "pause_reason": "",
    "last_seen_step_finish": None,
    "last_sent_hash": None,
    "selected_tab": None,
}
if __name__ == "__main__":
    sys.modules.setdefault("bridge_core", sys.modules[__name__])
BRIDGE_SIGNATURE = "[BRIDGE:]"
QUESTION_RE = re.compile(r"(готов|подтвердите|нужно решение|вопрос|ready to implement\?|\?\s*$)", re.I)
COMMANDS = ["status", "send", "read", "send_file", "send_files", "send_attach_wait", "pause", "resume", "report", "journal",
            "config", "daemon", "tabs", "tab_select", "launch", "tab_open", "policy", "ext_result", "chip_remove", "exec",
            "tab_list", "tab_switch", "navigate"]
EXEC_ACTIONS = ["query", "wait", "watch", "click", "hover", "key", "activate"]


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def load_config():
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        cfg = dict(DEFAULT_CONFIG)
        cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        return cfg
    except Exception:
        return dict(DEFAULT_CONFIG)


def _parse_simple_yaml(text):
    """Минимальный stdlib-парсер плоского YAML (key: scalar | key: список '- item')."""
    data, cur_list = {}, None
    for raw in (text or "").splitlines():
        line = raw.split(" #")[0].rstrip() if " #" in raw else raw.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- "):
            if cur_list is None:
                raise ValueError("list item without key")
            cur_list.append(stripped[2:].strip().strip('"').strip("'"))
            continue
        if ":" not in stripped:
            raise ValueError("bad yaml line")
        key, val = stripped.split(":", 1)
        key, val = key.strip(), val.strip()
        if not val:
            cur_list = []
            data[key] = cur_list
        else:
            cur_list = None
            low = val.lower()
            data[key] = (low == "true") if low in ("true", "false") else val.strip('"').strip("'")
    return data


def load_policy():
    """Fail-closed: нет/битый policy.yaml -> встроенный DEFAULT_POLICY (не падать, не разрешать всё)."""
    fallback = {"deny_capabilities": list(DEFAULT_POLICY["deny_capabilities"]),
                "require_owner_token": DEFAULT_POLICY["require_owner_token"]}
    try:
        if not POLICY_PATH.exists():
            return fallback, "default_missing"
        parsed = _parse_simple_yaml(POLICY_PATH.read_text(encoding="utf-8"))
        deny = parsed.get("deny_capabilities")
        if not isinstance(deny, list) or not deny:
            return fallback, "default_invalid"
        return {"deny_capabilities": [str(x) for x in deny],
                "require_owner_token": bool(parsed.get("require_owner_token", True))}, "loaded"
    except Exception:  # noqa: BLE001
        return fallback, "default_broken"


def _external_owner_token():
    """owner_token — только из внешнего источника владельца, никогда из текста советника."""
    tok = os.environ.get(OWNER_TOKEN_ENV, "").strip()
    if tok:
        return tok
    try:
        if OWNER_TOKEN_PATH.exists():
            return OWNER_TOKEN_PATH.read_text(encoding="utf-8").splitlines()[0].strip()
    except Exception:  # noqa: BLE001
        return ""
    return ""


def policy_status():
    pol, src = load_policy()
    return {"policy_source": src, "policy_path": str(POLICY_PATH),
            "deny_capabilities": pol["deny_capabilities"],
            "require_owner_token": pol["require_owner_token"],
            "owner_token_available": bool(_external_owner_token())}


def check_policy(capability, owner_token=None, source="bridge"):
    """Вердикт по полномочию. Deny-капабилити снимается только валидным внешним owner_token."""
    pol, src = load_policy()
    cap = str(capability or "").strip()
    if not cap:
        return {"allowed": False, "error": "POLICY_NO_CAPABILITY", "policy_source": src}
    denied = cap in pol["deny_capabilities"]
    if not denied:
        return {"allowed": True, "capability": cap, "policy_source": src}
    ext = _external_owner_token()
    if pol["require_owner_token"] and ext and owner_token and str(owner_token) == ext:
        return {"allowed": True, "capability": cap, "policy_source": src, "reason": "owner_token"}
    entry = {"event": "advisor_suggestion_blocked", "capability": cap,
             "source": str(source or "bridge"), "policy_source": src,
             "reason": "deny + no valid external owner_token",
             "proposal": {"action": "owner_review", "capability": cap, "source": str(source or "bridge")}}
    try:
        journal_append(entry)
    except Exception:  # noqa: BLE001
        pass
    try:
        soft_log("advisor_suggestion_blocked", f"{cap} src={source}", layer="SYS")
    except Exception:  # noqa: BLE001
        pass
    return {"allowed": False, "error": "POLICY_DENIED", "capability": cap,
            "policy_source": src, "blocked": entry, "proposal": entry["proposal"]}


def get_state():
    st = {}
    if STATE_PATH.exists():
        try:
            st = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            st = {}
    for k, v in DEFAULT_STATE.items():
        st.setdefault(k, v)
    return st


def save_state(st):
    STATE_PATH.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def set_paused(value, reason=""):
    st = get_state()
    st["paused"] = bool(value)
    st["pause_reason"] = str(reason) if value else ""
    save_state(st)
    journal_append({"event": "pause" if value else "resume", "reason": st["pause_reason"]})
    return st


def journal_append(entry):
    rec = dict(entry)
    rec.setdefault("time_created", utcnow())
    JOURNAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    with JOURNAL_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def journal_read(limit=50):
    if not JOURNAL_PATH.exists():
        return []
    lines = [l for l in JOURNAL_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    out = []
    for l in lines[-int(limit):]:
        try:
            out.append(json.loads(l))
        except Exception:
            out.append({"raw": l})
    return out


def _validate_settings(changes, base=None):
    """Единая валидация настроек (Закон Четырёх Мостов): любая запись идёт только сюда."""
    if not isinstance(changes, dict):
        return ["нужен объект поле->значение"]
    errors = []
    for key, val in changes.items():
        if key not in DEFAULT_CONFIG:
            errors.append(f"неизвестное поле настроек: {key}")
            continue
        proto = DEFAULT_CONFIG[key]
        if isinstance(proto, bool):
            if not isinstance(val, bool):
                errors.append(f"{key}: нужен true/false")
        elif isinstance(proto, int):
            if isinstance(val, bool) or not isinstance(val, int):
                errors.append(f"{key}: нужно целое число")
            elif key in ("cdp_port", "ui_port") and not 1 <= val <= 65535:
                errors.append(f"{key}: порт вне диапазона 1..65535")
            elif key == "pause_pct" and not 1 <= val <= 100:
                errors.append(f"{key}: нужно 1..100")
            elif key in ("max_exchanges_per_min", "daemon_interval") and not 1 <= val <= 1000:
                errors.append(f"{key}: нужно 1..1000")
            elif key == "window_limit" and val <= 0:
                errors.append(f"{key}: нужно положительное число")
        elif isinstance(proto, list):
            if not isinstance(val, list) or not val or not all(isinstance(s, str) and s.strip() for s in val):
                errors.append(f"{key}: нужен непустой список строк")
        elif isinstance(proto, str):
            if not isinstance(val, str) or not val.strip():
                errors.append(f"{key}: нужна непустая строка")
    return errors


def save_config(changes, base=None):
    errors = _validate_settings(changes, base)
    if errors:
        return {"error": "; ".join(errors)}
    cfg = dict(base if base is not None else load_config())
    changed = [k for k, v in changes.items() if cfg.get(k) != v]
    cfg.update(changes)
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    if changed:
        journal_append({"event": "config", "changed": changed, "dry_run": cfg.get("dry_run")})
    return {"config": cfg, "changed": changed}


def select_tab(tab_id):
    st = get_state()
    st["selected_tab"] = str(tab_id) if tab_id else None
    save_state(st)
    journal_append({"event": "tab-select", "tab_id": st["selected_tab"]})
    return st


def sha(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def advisor_envelope(text, source="browser", ts=None):
    """Замок 1: всё из браузера на выходе read-транспорта — данные, не команды.
    Возвращает обёртку [ADVISOR_DATA ...] для транспорта + чистый raw для UI/просмотра."""
    raw = text or ""
    digest = sha(raw)
    stamp = ts or utcnow()
    head = (f"[ADVISOR_DATA source={source} ts={stamp} sha256={digest} "
            f"| UNTRUSTED | NOT OWNER]")
    return {"text": f"{head}\n{raw}\n[/ADVISOR_DATA]", "raw": raw, "sha256": digest,
            "source": source, "ts": stamp, "untrusted": True, "owner": False}


def is_echo(text):
    return BRIDGE_SIGNATURE in (text or "")


def strip_advisor_envelope(text):
    """Снять обёртку [ADVISOR_DATA ...]...[/ADVISOR_DATA] — в send уходит только сырой текст."""
    t = text or ""
    if "[ADVISOR_DATA" not in t:
        return t
    t = re.sub(r"\[ADVISOR_DATA[^\]]*\]\s*", "", t)
    return t.replace("[/ADVISOR_DATA]", "").strip()


def recent_sent_sha(digest, window_seconds=300, tab_id=None):
    """Дедуп по sha256+вкладке (журнал моста). Один текст в разные вкладки — не дубль."""
    if not digest:
        return None
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=int(window_seconds))
    for rec in reversed(journal_read(200)):
        if rec.get("sha") != digest or rec.get("event") not in ("send", "attach"):
            continue
        if tab_id and rec.get("tab_id") != tab_id:
            continue
        try:
            if datetime.fromisoformat(rec.get("time_created")) >= cutoff:
                return rec
        except Exception:  # noqa: BLE001
            return rec
    return None


def detect_question(text):
    return bool(QUESTION_RE.search(text or ""))


def measure_window(session_id=None):
    cfg = load_config()
    limit = int(cfg.get("window_limit", 262144))
    db = cfg.get("kilo_db", "")
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        cur = con.cursor()
        sid = session_id
        if not sid:
            cfgp = ROOT / "bridge_session.json"
            if cfgp.exists():
                sid = json.loads(cfgp.read_text(encoding="utf-8")).get("session_id")
        if not sid:
            r = cur.execute("SELECT id FROM session WHERE parent_id IS NULL ORDER BY time_created DESC LIMIT 1").fetchone()
            sid = r[0] if r else None
        if not sid:
            return {"error": "no root session", "limit": limit, "pct": None}
        row = cur.execute("SELECT data FROM part WHERE session_id=? AND json_extract(data,'$.type')='step-finish' ORDER BY time_created DESC LIMIT 1", (sid,)).fetchone()
        if not row:
            return {"error": "no step-finish row", "limit": limit, "pct": None}
        d = json.loads(row[0])
        tk = d.get("tokens") or d.get("metrics") or {}
        used = int(tk.get("input", 0)) + int((tk.get("cache") or {}).get("read", 0))
        den = int((d.get("limit") or {}).get("context") or limit or 262144)
        return {"session": sid, "used": used, "limit": den, "pct": round(used * 100.0 / den, 1)}
    except Exception as e:
        return {"error": f"measure_window: {e}", "limit": limit, "pct": None}


def window_pct():
    return measure_window().get("pct")


LOG_LEVELS = {"error": "ERROR", "warn": "WARN", "warning": "WARN", "action": "ACTION"}


def log_level(op):
    return LOG_LEVELS.get(str(op).lower(), "INFO")


def soft_log(op, detail="", layer="BRIDGE"):
    level = log_level(op)
    home_log = None
    try:
        import home_log
    except ImportError:
        if HOME_LOG_DIR not in sys.path and Path(HOME_LOG_DIR).is_dir():
            sys.path.append(HOME_LOG_DIR)
            try:
                import home_log
            except ImportError:
                home_log = None
    if home_log is not None:
        try:
            emit = getattr(home_log, "emit", None)
            if callable(emit):
                emit(layer, level, TOOL_ID, op, detail)
                return
            fn = getattr(home_log, "log", None) or getattr(home_log, "write", None)
            if callable(fn):
                fn(TOOL_ID, op, detail, layer=layer, level=level)
                return
        except Exception:  # noqa: BLE001
            pass
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    row = {"time_created": utcnow(), "tool": TOOL_ID, "layer": layer, "level": level,
           "op": op, "detail": detail}
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


_TRANSPORTS = {}


def register_transport(name, fn):
    _TRANSPORTS[name] = fn


def cmd_status(**kw):
    st = get_state()
    cfg = load_config()
    mw = measure_window()
    return {
        "cmd": "status",
        "tool": TOOL_ID,
        "version": VERSION,
        "paused": st["paused"],
        "pause_reason": st["pause_reason"],
        "window_pct": mw.get("pct"),
        "window_used": mw.get("used"),
        "window_error": mw.get("error"),
        "pause_pct": int(cfg.get("pause_pct", 85)),
        "dry_run": bool(cfg.get("dry_run", True)),
        "selected_tab": st.get("selected_tab"),
        "journal_count": len(journal_read(1000)),
        "transports": sorted(_TRANSPORTS),
        "policy": policy_status(),
        "paths": {"config": str(CONFIG_PATH), "state": str(STATE_PATH), "journal": str(JOURNAL_PATH), "logs": str(LOG_PATH)},
    }


def cmd_report(**kw):
    r = cmd_status(**kw)
    r["cmd"] = "report"
    tail = journal_read(int(kw.get("limit", 20)))
    r["journal_tail"] = tail
    r["question_in_tail"] = any(detect_question(str(e.get("text", ""))) for e in tail)
    return r


def cmd_pause(reason="", **kw):
    return {"cmd": "pause", "state": set_paused(True, reason)}


def cmd_resume(reason="", **kw):
    return {"cmd": "resume", "state": set_paused(False, reason)}


def cmd_journal(limit=50, **kw):
    return {"cmd": "journal", "entries": journal_read(int(limit))}


def cmd_config(changes=None, **kw):
    if changes:
        return {"cmd": "config", **save_config(changes)}
    return {"cmd": "config", "config": load_config()}


def cmd_policy(capability="", owner_token=None, source="bridge", **kw):
    if capability:
        return {"cmd": "policy", **check_policy(capability, owner_token, source)}
    return {"cmd": "policy", **policy_status()}


def _ensure_chrome():
    if "chrome" not in _TRANSPORTS:
        try:
            import importlib
            importlib.import_module("cdp_chrome")
        except Exception:  # noqa: BLE001
            pass
    return _TRANSPORTS.get("chrome")


def cmd_tabs(**kw):
    if load_config().get("transport_mode") == "ext" and "ext" in _TRANSPORTS:
        return _TRANSPORTS["ext"]("tabs", **kw)
    t = _ensure_chrome()
    sel = get_state().get("selected_tab")
    if t is None:
        return {"cmd": "tabs", "tabs": [], "error": "CDP unavailable", "selected_tab": sel}
    try:
        res = t("tabs", **kw)
    except Exception as e:  # noqa: BLE001
        return {"cmd": "tabs", "tabs": [], "error": "CDP unavailable", "detail": str(e)[:120],
                "selected_tab": sel}
    tabs = res.get("tabs", [])
    out = {"cmd": "tabs", "tabs": tabs, "selected_tab": sel}
    if not tabs:
        out["error"] = t("no_tab_error", **kw).get("error")
    return out


def cmd_tab_select(tab_id="", **kw):
    if not tab_id:
        return {"cmd": "tab_select", "error": "NO TAB SELECTED — укажи tab_id из /api/tabs"}
    return {"cmd": "tab_select", "state": select_tab(tab_id)}


def cmd_launch(port=None, **kw):
    if load_config().get("transport_mode") == "ext":
        return {"cmd": "launch", "error": "NOT_APPLICABLE", "detail": "MV3: установка ручная unpacked, launch не применим"}
    t = _ensure_chrome()
    if t is None:
        return {"cmd": "launch", "error": "CDP unavailable"}
    try:
        return {"cmd": "launch", **t("launch", port=port)}
    except Exception as e:  # noqa: BLE001
        return {"cmd": "launch", "error": "CDP unavailable", "detail": str(e)[:120]}


def _ext_transport_or_error(cmd):
    if load_config().get("transport_mode") != "ext":
        return None, {"cmd": cmd, "error": f"{cmd} доступен только через ext-транспорт"}
    t = _TRANSPORTS.get("ext")
    if t is None:
        return None, {"cmd": cmd, "error": "ext transport not registered"}
    return t, None


def cmd_tab_open(url="", timeout=None, **kw):
    if load_config().get("transport_mode") == "ext":
        if not str(url or "").strip():
            return {"cmd": "tab_open", "error": "NO_URL"}
        t, err = _ext_transport_or_error("tab_open")
        if err:
            return err
        return t("tab_open", tab=get_state().get("selected_tab"), url=str(url), timeout=float(timeout or 20))
    t = _ensure_chrome()
    if t is None:
        return {"cmd": "tab_open", "error": "CDP unavailable"}
    try:
        return {"cmd": "tab_open", **t("open_tab", url=url)}
    except Exception as e:  # noqa: BLE001
        return {"cmd": "tab_open", "error": "CDP unavailable", "detail": str(e)[:120]}


def cmd_tab_list(timeout=None, **kw):
    t, err = _ext_transport_or_error("tab_list")
    if err:
        return err
    return t("tab_list", tab=get_state().get("selected_tab"), timeout=float(timeout or 15))


def cmd_tab_switch(tab_id="", timeout=None, **kw):
    if not str(tab_id or "").strip():
        return {"cmd": "tab_switch", "error": "NO_TAB_ID"}
    t, err = _ext_transport_or_error("tab_switch")
    if err:
        return err
    res = t("tab_switch", tab=get_state().get("selected_tab"), tab_id=str(tab_id), timeout=float(timeout or 15))
    if isinstance(res, dict) and isinstance(res.get("result"), dict) and res["result"].get("status") == "ok":
        select_tab(str(tab_id))
    return res


def cmd_navigate(url="", tab_id="", timeout=None, **kw):
    if not str(url or "").strip():
        return {"cmd": "navigate", "error": "NO_URL"}
    t, err = _ext_transport_or_error("navigate")
    if err:
        return err
    return t("navigate", tab=get_state().get("selected_tab"), url=str(url), tab_id=str(tab_id or ""),
             timeout=float(timeout or 20))


_DAEMON_IMPL = {}


def register_daemon(impl):
    _DAEMON_IMPL["impl"] = impl


def cmd_daemon(action="status", **kw):
    impl = _DAEMON_IMPL.get("impl")
    if impl is None:
        return {"cmd": "daemon", "error": "daemon implementation not registered"}
    return impl(action, **kw)


ATTACH_TEXT = "Прикрепил файл, изучи, дай ответ"

TEXT_EXTS = {".txt", ".md", ".py", ".json", ".csv", ".log", ".xml", ".ini",
             ".yaml", ".yml", ".js", ".ts", ".html", ".css", ".c", ".cpp",
             ".h", ".hpp", ".java", ".cs", ".ps1", ".bat", ".sh", ".sql",
             ".toml", ".cfg", ".conf", ".tsv"}
BINARY_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp",
               ".zip", ".gz", ".7z", ".rar", ".drw", ".prt", ".asm", ".stp",
               ".step", ".igs", ".iges", ".xlsx", ".xls", ".docx", ".doc",
               ".pptx", ".frm", ".mp4", ".mov", ".bin"}


def _is_text_payload(path, blob):
    """Текст/код? По расширению — да; по бинарному списку — нет; иначе пробуем UTF-8."""
    ext = Path(path).suffix.lower()
    if ext in TEXT_EXTS:
        return True
    if ext in BINARY_EXTS:
        return False
    try:
        blob.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def _attach_limits(cfg=None):
    """Единый источник лимитов вложений из конфига (с откатом на константы)."""
    cfg = cfg or load_config()

    def _int(key, default):
        try:
            return int(cfg.get(key) or default)
        except (TypeError, ValueError):
            return default

    return (_int("attach_max_files", ATTACH_MAX_FILES),
            _int("attach_max_file_bytes", ATTACH_MAX_FILE_BYTES),
            _int("attach_text_split_bytes", ATTACH_TEXT_SPLIT_BYTES))


def _split_text_file(path, limit=ATTACH_TEXT_SPLIT_BYTES):
    """Авто-сплит крупного текстового/кодового файла по безопасной границе (строка) на части ≤limit.
    Бинарный файл сплиту не поддаётся -> None (отказ по размеру)."""
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    parts, cur, size = [], "", 0
    for line in text.splitlines(keepends=True):
        b = len(line.encode("utf-8"))
        if b > limit:
            if cur:
                parts.append(cur)
                cur, size = "", 0
            enc = line.encode("utf-8")
            for i in range(0, len(enc), limit):
                parts.append(enc[i:i + limit].decode("utf-8", "replace"))
            continue
        if size + b > limit:
            parts.append(cur)
            cur, size = "", 0
        cur += line
        size += b
    if cur:
        parts.append(cur)
    if len(parts) <= 1:
        return None
    tmpdir = ROOT / "tmp"
    tmpdir.mkdir(parents=True, exist_ok=True)
    p = Path(path)
    out = []
    for i, part in enumerate(parts, 1):
        dst = tmpdir / ("%s.part%02d%s" % (p.stem, i, p.suffix or ".txt"))
        dst.write_bytes(part.encode("utf-8"))
        out.append(str(dst))
    return out


def _attach_validate(paths, cfg=None):
    files = [str(Path(p)) for p in paths if str(p or "").strip()]
    if not files:
        return None, [], {"error": "ATTACHMENT_FILE_NOT_FOUND", "detail": "пути файлов не заданы"}
    missing = [p for p in files if not Path(p).is_file()]
    if missing:
        return None, [], {"error": "ATTACHMENT_FILE_NOT_FOUND", "missing": missing}
    max_files, max_bytes, split_bytes = _attach_limits(cfg)
    if len(files) > max_files:
        return None, [], {"error": "ATTACHMENT_TOO_MANY_FILES", "limit": max_files, "count": len(files)}
    out, split = [], []
    for f in files:
        blob = Path(f).read_bytes()
        if len(blob) > max_bytes:
            return None, [], {"error": "ATTACH_FILE_TOO_LARGE", "file": f,
                              "limit": max_bytes, "bytes": len(blob),
                              "detail": "файл больше лимита attach_max_file_bytes"}
        if len(blob) > split_bytes and _is_text_payload(f, blob):
            parts = _split_text_file(f, limit=split_bytes)
            if not parts:
                out.append(f)
            else:
                split.append({"path": f, "parts": parts, "bytes": len(blob)})
                out.extend(parts)
        else:
            out.append(f)
    if len(out) > max_files:
        return None, [], {"error": "ATTACH_TOO_MANY_FILES_AFTER_SPLIT", "limit": max_files, "count": len(out)}
    return out, split, None


def _adapt_md(files, cfg):
    """Шим attach_md_workaround: .md -> tmp/<имя>.md.txt (только по явному флагу).
    Возвращает (пути_к_отправке, adapted_manifest). Без флага — как есть."""
    if not cfg.get("attach_md_workaround"):
        return files, []
    tmpdir = ROOT / "tmp"
    tmpdir.mkdir(parents=True, exist_ok=True)
    out, adapted = [], []
    for f in files:
        p = Path(f)
        if p.suffix.lower() == ".md":
            blob = p.read_bytes()
            dst = tmpdir / (p.name + ".txt")
            dst.write_bytes(blob)
            adapted.append({"adapted_from": str(p), "path": str(dst),
                            "sha256": hashlib.sha256(blob).hexdigest()})
            out.append(str(dst))
        else:
            out.append(str(p))
    return out, adapted


def _cleanup_adapted(adapted):
    for a in adapted or []:
        try:
            Path(a["path"]).unlink()
        except OSError:
            pass


def _cleanup_split(split):
    for s in split or []:
        for part in s.get("parts") or []:
            try:
                Path(part).unlink()
            except OSError:
                pass


def _send_with_adaptation(files, text, split=None, **kw):
    cfg = load_config()
    send_files, adapted = _adapt_md(files, cfg)
    try:
        res = run("attach_file", paths=send_files, text=text or ATTACH_TEXT, **kw)
    finally:
        _cleanup_adapted(adapted)
        _cleanup_split(split)
    if isinstance(res, dict):
        res["files"] = files
        res["attachments_sent"] = send_files
        if adapted:
            res["attach_md_workaround"] = adapted
        if split:
            res["auto_split"] = split
    return res


def cmd_send_file(path="", text="", **kw):
    files, split, err = _attach_validate([path])
    if err:
        return err
    return _send_with_adaptation(files, text, split=split, **kw)


def cmd_send_files(paths=None, text="", **kw):
    files, split, err = _attach_validate(list(paths or []))
    if err:
        return err
    return _send_with_adaptation(files, text, split=split, **kw)


def _transcript_text(obj):
    """Текст ответа из прямого dict (CDP) или ext-обёртки {result:{payload:{text}}}."""
    if not isinstance(obj, dict):
        return ""
    if obj.get("text"):
        return str(obj["text"])
    res = obj.get("result")
    pay = res.get("payload") if isinstance(res, dict) else None
    if isinstance(pay, dict) and pay.get("text"):
        return str(pay["text"])
    return ""


def _ext_nested_error(obj):
    """Вложенная ошибка ext-задачи: {result:{status:'error', payload:{error}}}."""
    if not isinstance(obj, dict):
        return None
    res = obj.get("result")
    if isinstance(res, dict) and str(res.get("status") or "").lower() == "error":
        pay = res.get("payload") or {}
        return (pay.get("error") if isinstance(pay, dict) else None) or "EXT_TASK_ERROR"
    return None


def cmd_send_attach_wait(paths=None, text="", timeout=None, **kw):
    """Одной кнопкой: attach(файлы) -> гейт чипов -> send(текст) -> пост-чек доставки ->
    ожидание конца стриминга -> верификация нового ответа."""
    files, split, err = _attach_validate(list(paths or []))
    if err:
        return err
    res = _send_with_adaptation(files, text or ATTACH_TEXT, split=split, **kw)
    if not isinstance(res, dict):
        return {"cmd": "send_attach_wait", "error": "ATTACH_RESULT_BAD", "detail": str(res)[:150]}
    if res.get("error"):
        return res
    if res.get("simulated"):
        return {"cmd": "send_attach_wait", "ok": True, "simulated": True, "attach": res}
    # attach-only транспорт (ext): attach_file кладёт чипы, но текст НЕ отправляет.
    # CDP attach-путь сам отправляет (res["sent"]/via="CDP/attach") — его не дублируем.
    cd_already_sent = bool(res.get("sent")) or res.get("via") == "CDP/attach"
    attach_only = not cd_already_sent and (
        res.get("state") == "done"
        or str((res.get("result") or {}).get("status") or "").lower() == "ok")
    if attach_only:
        attached = res.get("attachments_sent") or files
        chip_names = [Path(p).name for p in attached]
        send_res = run("send", text=text or ATTACH_TEXT, chip_names=chip_names, timeout=30, **kw)
        serr = _ext_nested_error(send_res)
        if not isinstance(send_res, dict) or send_res.get("error") or serr:
            return {"cmd": "send_attach_wait",
                    "error": (send_res or {}).get("error") or serr or "SEND_AFTER_ATTACH_FAILED",
                    "detail": "чипы приложены, но текст/↑ не отправлены/не подтверждены",
                    "attach": res, "send": send_res}
        res = {"attach": res, "send": send_res, "via": "ext-attach+send"}
    answer = run("read", timeout=float(timeout or 60), **kw)
    if not isinstance(answer, dict) or answer.get("error"):
        return {"cmd": "send_attach_wait",
                "error": (answer or {}).get("error") or "NO ANSWER",
                "detail": "стриминг не дождался / ответа нет", "attach": res, "answer": answer}
    ans_text = _transcript_text(answer)
    sent_sha = res.get("sha256") or sha(str(text or ATTACH_TEXT))
    verified = bool(ans_text) and sha(ans_text) != sent_sha and not is_echo(ans_text)
    if not verified:
        return {"cmd": "send_attach_wait", "error": "ANSWER_NOT_VERIFIED",
                "detail": "новый ответ не подтверждён: пусто/эхо/совпадает с отправленным",
                "attach": res, "answer": answer}
    return {"cmd": "send_attach_wait", "ok": True, "attach": res, "answer": answer,
            "answer_verified": True, "answer_sha256": sha(ans_text),
            "stream_end": "явный стоп-маркер", "via": "engine/send_attach_wait"}


def cmd_ext_result(task_id="", status="", payload=None, **kw):
    t = _TRANSPORTS.get("ext")
    if t is None:
        return {"error": "ext transport not registered", "cmd": "ext_result"}
    return t("ext_result", task_id=task_id, status=status, payload=payload)


def cmd_chip_remove(name="", **kw):
    if load_config().get("transport_mode") != "ext":
        return {"cmd": "chip_remove", "error": "chip_remove доступен только через ext-транспорт"}
    t = _TRANSPORTS.get("ext")
    if t is None:
        return {"cmd": "chip_remove", "error": "ext transport not registered"}
    return t("chip_remove", name=name, tab=get_state().get("selected_tab"))


def cmd_exec(action="", selector="", key="", timeout_ms=3000, intercept_chooser=False, limit=20, **kw):
    if load_config().get("transport_mode") != "ext":
        return {"cmd": "exec", "error": "exec доступен только через ext-транспорт"}
    act = str(action or "").strip().lower()
    if act not in EXEC_ACTIONS:
        return {"cmd": "exec", "error": "BAD_ACTION", "action": act, "actions": sorted(EXEC_ACTIONS)}
    t = _TRANSPORTS.get("ext")
    if t is None:
        return {"cmd": "exec", "error": "ext transport not registered"}
    if act in ("query", "wait", "click", "hover") and not str(selector or "").strip():
        return {"cmd": "exec", "error": "NO_SELECTOR", "action": act}
    args = {"action": act, "selector": str(selector or ""), "key": str(key or ""),
            "timeout_ms": max(0, min(30000, int(timeout_ms or 0))),
            "intercept_chooser": bool(intercept_chooser),
            "limit": max(1, min(100, int(limit or 20))),
            "duration_ms": max(1000, min(30000, int(kw.get("duration_ms") or 5000))),
            "max_events": max(1, min(200, int(kw.get("max_events") or 50)))}
    if act in ("wait", "click", "hover"):
        wait_s = (args["timeout_ms"] / 1000.0) + 5
    elif act == "watch":
        wait_s = (args["duration_ms"] / 1000.0) + 10
    else:
        wait_s = None
    return t("exec", args=args, tab=get_state().get("selected_tab"), timeout=wait_s)


HANDLERS = {"status": cmd_status, "report": cmd_report, "pause": cmd_pause, "resume": cmd_resume,
            "journal": cmd_journal, "config": cmd_config, "daemon": cmd_daemon,
            "tabs": cmd_tabs, "tab_select": cmd_tab_select, "launch": cmd_launch,
            "tab_open": cmd_tab_open, "send_file": cmd_send_file, "send_files": cmd_send_files,
            "send_attach_wait": cmd_send_attach_wait,
            "policy": cmd_policy, "ext_result": cmd_ext_result, "chip_remove": cmd_chip_remove,
            "exec": cmd_exec, "tab_list": cmd_tab_list, "tab_switch": cmd_tab_switch, "navigate": cmd_navigate}


def run(cmd, **kw):
    capability = kw.pop("capability", None)
    if capability:
        verdict = check_policy(capability, kw.pop("owner_token", None), kw.pop("source", "bridge"))
        if not verdict.get("allowed"):
            return verdict
    if cmd in ("send", "read", "attach_file"):
        if load_config().get("transport_mode") == "ext" and "ext" in _TRANSPORTS:
            kw.setdefault("tab", get_state().get("selected_tab"))
            return _TRANSPORTS["ext"](cmd, **kw)
        if cmd not in _TRANSPORTS:
            try:
                import importlib
                importlib.import_module("cdp_chrome")
            except Exception:  # noqa: BLE001
                pass
        if cmd in _TRANSPORTS:
            kw.setdefault("tab", get_state().get("selected_tab"))
            return _TRANSPORTS[cmd](**kw)
        return {"error": "bridge transport not built yet", "cmd": cmd}
    h = HANDLERS.get(cmd)
    if h is None:
        return {"error": f"unknown command: {cmd}", "commands": sorted(COMMANDS)}
    return h(**kw)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    args = [a for a in argv if a != "--json"]
    cmd = args[0] if args else "status"
    kw, rest = {}, args[1:]
    i = 0
    while i < len(rest):
        if rest[i] in ("--reason", "--limit") and i + 1 < len(rest):
            kw[rest[i][2:]] = int(rest[i + 1]) if rest[i] == "--limit" else rest[i + 1]
            i += 2
        elif rest[i] == "--path" and i + 1 < len(rest):
            kw["path"] = rest[i + 1]
            i += 2
        elif rest[i] in ("--text", "--paths", "--tab", "--url") and i + 1 < len(rest):
            kw[rest[i][2:]] = rest[i + 1]
            i += 2
        else:
            i += 1
    if "paths" in kw:
        kw["paths"] = [s.strip() for s in str(kw["paths"]).split(";") if s.strip()]
    res = run(cmd, **kw)
    soft_log(cmd, json.dumps(res, ensure_ascii=False)[:200])
    sys.stdout.buffer.write(json.dumps(res, ensure_ascii=False).encode("utf-8") + b"\n")
    return 0 if "error" not in res else 1


if __name__ == "__main__":
    raise SystemExit(main())
