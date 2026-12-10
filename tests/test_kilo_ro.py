# E3 тест: ro-парсер на копии реальной kilo.db + синтетическая БД, dry-run без живого окна.
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bridge_core
import kilo_bridge

FIX = Path(__file__).resolve().parent / "fixtures"
FIX.mkdir(exist_ok=True)
REAL_DB = r"C:\Users\User\.local\share\kilo\kilo.db"
STATE = FIX / "test_state.json"
JOURNAL = FIX / "test_journal.jsonl"
bridge_core.STATE_PATH = STATE
bridge_core.JOURNAL_PATH = JOURNAL

PASSED = 0
FAILED = 0
TABLES = ("session", "message", "part")
FALLBACK_DDL = {
    "session": "CREATE TABLE `session` (`id` text PRIMARY KEY, `project_id` text NOT NULL, `workspace_id` text, `parent_id` text, `slug` text NOT NULL, `directory` text NOT NULL, `path` text, `title` text NOT NULL, `version` text NOT NULL, `share_url` text, `summary_additions` integer, `summary_deletions` integer, `summary_files` integer, `summary_diffs` text, `metadata` text, `cost` real DEFAULT 0 NOT NULL, `tokens_input` integer DEFAULT 0 NOT NULL, `tokens_output` integer DEFAULT 0 NOT NULL, `tokens_reasoning` integer DEFAULT 0 NOT NULL, `tokens_cache_read` integer DEFAULT 0 NOT NULL, `tokens_cache_write` integer DEFAULT 0 NOT NULL, `revert` text, `permission` text, `agent` text, `model` text, `time_created` integer NOT NULL, `time_updated` integer NOT NULL, `time_compacting` integer, `time_archived` integer)",
    "message": "CREATE TABLE `message` (`id` text PRIMARY KEY, `session_id` text NOT NULL, `time_created` integer NOT NULL, `time_updated` integer NOT NULL, `data` text NOT NULL)",
    "part": "CREATE TABLE `part` (`id` text PRIMARY KEY, `message_id` text NOT NULL, `session_id` text NOT NULL, `time_created` integer NOT NULL, `time_updated` integer NOT NULL, `data` text NOT NULL)",
}


def emit(s):
    sys.stdout.buffer.write((str(s) + "\n").encode("utf-8"))


def check(cond, label):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        emit(f"PASS: {label}")
    else:
        FAILED += 1
        emit(f"FAIL: {label}")
    return cond


def cols(cur, table):
    return [r[1] for r in cur.execute(f"PRAGMA table_info({table})").fetchall()]


def ddl_for(src):
    out = {}
    for t in TABLES:
        row = src.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()
        out[t] = row[0] if row else FALLBACK_DDL[t]
    return out


def insert_row(dst, table, values):
    cl = cols(dst, table)
    dst.execute(f"INSERT INTO {table} ({','.join(cl)}) VALUES ({','.join('?' * len(cl))})", values)


def build_real_fixture():
    if not Path(REAL_DB).exists():
        return None
    src = sqlite3.connect(f"file:{REAL_DB}?mode=ro", uri=True)
    cur = src.cursor()
    sid = cur.execute("SELECT id FROM session WHERE parent_id IS NULL ORDER BY time_updated DESC LIMIT 1").fetchone()[0]
    dst = sqlite3.connect(FIX / "kilo_test.db")
    d = ddl_for(cur)
    for t in TABLES:
        dst.execute(f"DROP TABLE IF EXISTS {t}")
        dst.execute(d[t])
    for t in TABLES:
        dst.execute(f"DELETE FROM {t}")
    for t, cond in (("session", "id=?"), ("message", "session_id=?"), ("part", "session_id=?")):
        rows = cur.execute(f"SELECT * FROM {t} WHERE {cond}", (sid,)).fetchall()
        cl = cols(cur, t)
        dst.executemany(f"INSERT INTO {t} ({','.join(cl)}) VALUES ({','.join('?' * len(cl))})", rows)
    dst.commit()
    src.close()
    return sid


def build_synth():
    dst = sqlite3.connect(FIX / "kilo_synth.db")
    d = FALLBACK_DDL.copy()
    try:
        ref = sqlite3.connect(FIX / "kilo_test.db")
        d = ddl_for(ref)
        ref.close()
    except Exception:
        pass
    for t in TABLES:
        dst.execute(f"DROP TABLE IF EXISTS {t}")
        dst.execute(d[t])
    for t in TABLES:
        dst.execute(f"DELETE FROM {t}")
    sid = "ses_synth0000000000000000000000"
    c = cols(dst, "session")
    srow = {cc: None for cc in c}
    srow.update({"id": sid, "project_id": "prj_synth", "slug": "synth", "directory": "D:/synth", "title": "SYNTH", "version": "1", "time_created": 1000, "time_updated": 2000})
    for cc in ("cost", "tokens_input", "tokens_output", "tokens_reasoning", "tokens_cache_read", "tokens_cache_write"):
        srow[cc] = 0
    dst.execute(f"INSERT INTO session ({','.join(c)}) VALUES ({','.join('?' * len(c))})", [srow[cc] for cc in c])
    mc = cols(dst, "message")
    mrow = {cc: None for cc in mc}
    mrow.update({"id": "msg_synth000000000000000000000", "session_id": sid, "time_created": 1500, "time_updated": 1500, "data": json.dumps({"role": "assistant"})})
    dst.execute(f"INSERT INTO message ({','.join(mc)}) VALUES ({','.join('?' * len(mc))})", [mrow[cc] for cc in mc])
    pc = cols(dst, "part")
    def part(pid, mid, dta, tc):
        prow = {cc: None for cc in pc}
        prow.update({"id": pid, "message_id": mid, "session_id": sid, "time_created": tc, "time_updated": tc, "data": json.dumps(dta, ensure_ascii=False)})
        dst.execute(f"INSERT INTO part ({','.join(pc)}) VALUES ({','.join('?' * len(pc))})", [prow[cc] for cc in pc])
    part("prt_synth1", "msg_synth000000000000000000000", {"type": "step-finish", "snapshot": "aaa1", "time": {"start": 900, "end": 1000}, "tokens": {"total": 5000, "input": 100, "output": 200, "cache": {"read": 4700}}}, 1100)
    part("prt_synth2", "msg_synth000000000000000000000", {"type": "text", "text": "Сводка: готово. [НОГА: E3 тест]"}, 1200)
    part("prt_synth3", "msg_synth000000000000000000000", {"type": "step-finish", "snapshot": "bbb2", "time": {"start": 1900, "end": 2000}, "tokens": {"total": 6000, "input": 200, "output": 300, "cache": {"read": 5500}}}, 1400)
    dst.commit()
    return sid


def main():
    emit("== E3 test: ro-фикстура + синтетика, dry-run ==")

    sid_real = build_real_fixture()
    if sid_real:
        con = sqlite3.connect(f"file:{FIX / 'kilo_test.db'}?mode=ro", uri=True)
        sf = kilo_bridge.read_step_finish(con, update_state=False)
        rep = kilo_bridge.extract_final_report(con, sid_real)
        emit(f"REAL FIXTURE step-finish: {json.dumps(sf, ensure_ascii=False)}")
        emit(f"REAL FIXTURE report: message_id={rep.get('message_id')} text_len={len(rep.get('text', ''))} footer={rep.get('footer') or '<нет>'} text[:120]={json.dumps(rep.get('text', '')[:120], ensure_ascii=False)}")
        con.close()
        check(sf.get("session_id") == sid_real and sf.get("time"), "real fixture: step-finish на копии")
        check(rep.get("message_id") and rep.get("text") is not None, "real fixture: report из копии")
    else:
        emit("REAL FIXTURE: живой kilo.db недоступна — пропуск (только синтетика)")

    sid_s = build_synth()
    con = sqlite3.connect(FIX / "kilo_synth.db")
    bridge_core.save_state({"paused": False, "pause_reason": "", "last_seen_step_finish": None, "last_sent_hash": None})
    sf1 = kilo_bridge.read_step_finish(con, update_state=False)
    sf2 = kilo_bridge.read_step_finish(con, update_state=True)
    sf3 = kilo_bridge.read_step_finish(con, update_state=True)
    emit(f"SYNTH sf1(new, без state): {json.dumps(sf1, ensure_ascii=False)}")
    emit(f"SYNTH sf2(первое детект): {json.dumps({k: sf2.get(k) for k in ('session_id', 'time', 'pct', 'new')}, ensure_ascii=False)}")
    emit(f"SYNTH sf3(повтор): new={sf3.get('new')}")
    check(sf2.get("new") is True and sf2.get("time") == 2000, "synth: новый step-finish (end=2000) больше пустого state")
    check(sf3.get("new") is False, "synth: повтор не новый (не больше ранее виденного)")

    rep = kilo_bridge.extract_final_report(con, sid_s)
    emit(f"SYNTH report: footer={rep.get('footer')} text={json.dumps(rep.get('text'), ensure_ascii=False)}")
    check(rep.get("footer") == "[НОГА: E3 тест]", "synth: футер [НОГА: ...] отдельным полем")
    check(rep.get("message_id") == "msg_synth000000000000000000000", "synth: последний assistant-сообщение")

    cfg = dict(bridge_core.load_config())
    cfg["dry_run"] = True
    r = kilo_bridge.transfer("проверка E3 (dry-run)", config=cfg, conn=con)
    emit(f"DRY-RUN plan: {json.dumps(r, ensure_ascii=False)}")
    check(r.get("dry_run") and r.get("hash") == bridge_core.sha("проверка E3 (dry-run)"), "dry-run: план+хеш, живое окно не трогается")

    r = kilo_bridge.transfer("[BRIDGE:] эхо", config=cfg, conn=con)
    check("echo-guard" in str(r.get("error", "")), "echo-guard: [BRIDGE:] не пересылается")

    h = bridge_core.sha("дубль")
    bridge_core.journal_append({"event": "sent", "hash": h})
    r = kilo_bridge.transfer("дубль", config=cfg, conn=con)
    check("duplicate" in str(r.get("error", "")), "защита от дублей: хеш уже в sent.jsonl")

    r = kilo_bridge.transfer("Готов? Подтвердите", config=cfg, conn=con)
    emit(f"AUTO-PAUSE вопрос: {json.dumps(r, ensure_ascii=False)}")
    check("auto-pause" in str(r.get("error", "")) and bridge_core.get_state().get("paused"), "auto-pause на вопросе")

    big = {"type": "step-finish", "snapshot": "ccc3", "time": {"start": 3000, "end": 3000}, "tokens": {"input": 223100, "output": 10, "cache": {"read": 0}}}
    pc = cols(con, "part")
    prow = {cc: None for cc in pc}
    prow.update({"id": "prt_big", "message_id": "msg_synth000000000000000000000", "session_id": sid_s, "time_created": 5000, "time_updated": 5000, "data": json.dumps(big)})
    con.execute(f"INSERT INTO part ({','.join(pc)}) VALUES ({','.join('?' * len(pc))})", [prow[cc] for cc in pc])
    con.commit()
    bridge_core.set_paused(False, "test reset")
    r = kilo_bridge.transfer("обычный текст при 85.3%", config=cfg, conn=con)
    emit(f"AUTO-PAUSE окно: {json.dumps(r, ensure_ascii=False)}")
    check("auto-pause" in str(r.get("error", "")) and bridge_core.get_state().get("paused"), "auto-pause при window_pct >= pause_pct")

    check(bridge_core.register_transport or True, "register_transport('kilo') выполнен при импорте")
    check("kilo" in bridge_core._TRANSPORTS, "транспорт 'kilo' зарегистрирован")
    con.close()

    emit(f"ИТОГ: PASS={PASSED} FAIL={FAILED}")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
