# -*- coding: utf-8 -*-
# CLI-мост (Закон №7): команды tool.json вызывают только bridge_core.run. Вывод — UTF-8 через buffer.
import json
import sys
from pathlib import Path

import bridge_core
import bridge_client

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import kilo_bridge  # noqa: F401  транспорт 'kilo'
    import cdp_chrome  # noqa: F401  транспорт 'chrome'
    import bridge_daemon  # noqa: F401  суточный сторож (регистрация impl)
except Exception as exc:  # noqa: BLE001
    TRANSPORT_ERROR = str(exc)[:150]
else:
    TRANSPORT_ERROR = ""

USAGE = ("python -X utf8 bridge_cli.py <status|send|read|send_file|send_files|send_attach_wait|chip_remove|exec|pause|resume|"
         "report|journal|config|daemon|tabs|tab_list|tab_select|tab_switch|tab_open|navigate|launch|policy> [args] [--json]")
BOOL_KEYS = {"intercept_chooser"}
INT_KEYS = {"limit", "timeout_ms", "duration_ms", "max_events"}


def parse(argv):
    as_json = "--json" in argv
    args = [a for a in argv if a != "--json"]
    cmd = args[0] if args else "status"
    kw = {}
    rest, i = args[1:], 0
    while i < len(rest):
        if rest[i].startswith("--"):
            key = rest[i][2:].replace("-", "_")
            if key in BOOL_KEYS:
                kw[key] = True
                i += 1
                continue
            if key == "text":
                vals, j = [], i + 1
                while j < len(rest) and not rest[j].startswith("--"):
                    vals.append(rest[j])
                    j += 1
                kw[key] = " ".join(vals)
                i = j
                continue
            if key == "text_file":
                try:
                    kw["text"] = Path(rest[i + 1]).read_text(encoding="utf-8-sig")
                except (OSError, IndexError) as exc:
                    kw["_cli_error"] = "TEXT_FILE_UNREADABLE: " + str(exc)[:120]
                i += 2
                continue
            if i + 1 < len(rest):
                kw[key] = int(rest[i + 1]) if key in INT_KEYS else rest[i + 1]
                if key == "profile" and cmd == "launch":
                    kw["profile_mode"] = kw[key]
                i += 2
            else:
                i += 1
        else:
            if cmd in ("tab_open", "navigate") and "url" not in kw:
                kw["url"] = rest[i]
            elif cmd == "send" and "text" not in kw:
                kw["text"] = rest[i]
            elif cmd == "exec" and "action" not in kw:
                kw["action"] = rest[i]
            i += 1
    return cmd, kw, as_json


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        sys.stdout.buffer.write((USAGE + "\n").encode("utf-8"))
        return 1
    cmd, kw, as_json = parse(argv)
    if kw.get("_cli_error"):
        res = {"cmd": cmd, "error": kw.pop("_cli_error")}
    else:
        if isinstance(kw.get("paths"), str):
            kw["paths"] = [s.strip() for s in kw["paths"].split(";") if s.strip()]
        wait = None
        if cmd == "exec":
            act = str(kw.get("action") or "").lower()
            if act == "watch":
                wait = int(kw.get("duration_ms") or 5000) / 1000.0 + 25
            else:
                wait = int(kw.get("timeout_ms") or 3000) / 1000.0 + 10
        elif cmd == "send_attach_wait":
            wait = float(kw.get("timeout") or 60) + 10
        res = bridge_client.call(cmd, timeout=wait, **kw)
    if TRANSPORT_ERROR:
        res["transport_import_error"] = TRANSPORT_ERROR
    bridge_core.soft_log("cli:" + cmd, json.dumps(res, ensure_ascii=False)[:200])
    if as_json:
        sys.stdout.buffer.write(json.dumps(res, ensure_ascii=False).encode("utf-8") + b"\n")
    else:
        lines = [f"[cli:{cmd}]"] + [f"{k}: {v}" for k, v in res.items() if k != "cmd"]
        sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf-8"))
    return 0 if "error" not in res else 1


if __name__ == "__main__":
    raise SystemExit(main())
